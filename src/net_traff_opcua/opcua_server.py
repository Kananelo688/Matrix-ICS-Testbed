#!/usr/bin/env python3
"""
opcua_server.py

MATRIX Testbed - Network Traffic OPC-UA Server

OVERVIEW
    This subsystem monitors the network traffic at an interface
    (we recommend connecting it to a SPAN port), and publishes the
    network traffic information via an OPC-UA server.
    Each network channel (a predefined destination and source IP/MAC,
    and vice versa) is listed as its own OPC-UA variable node.
    The node holds an array of strings, where each string is one packet,
    encoded as a JSON object (see PACKET FORMAT below).
    The node's value gets updated when:
    - a new batch of 100 packets is available to be published
    - a packet hasn't been published for over 5 seconds,
        triggering the entire channel to be published
    - the packet stream from `dumpcap` fails/terminates,
        so the remaining packets are published

    Packets are also saved to a classic `.pcap` file, in case using that for later analysis is easier.

PACKET FORMAT
    Every array element is a compact JSON object, with these keys:
        timestamp (float), length (int), src_mac, dst_mac, src_name, dst_name,
        src_ip, dst_ip, protocol (string), src_port, dst_port (int)
    Fields that don't apply to a packet (e.g. ports on ARP packets) are `null`.

CLI USAGE
    To run this subsystem, use:
        python opcua_server.py --id experiment_id

    The optional flags for the invocation are:
    - --description : free-text description for this run |
    - --iface : capture interface (device path or name from `dumpcap -D`) |
    - --results : directory to save result in |
    - -f : (no argument) forces saving data to the directory, without checking if data is being overwritten |

Author : MATRIX / Intelligent Connectivity Group - UCT
"""

# IMPORTS ================================

# External
import asyncio
import json
import threading
import traceback
from dataclasses import asdict
from asyncua import Server, ua
import time

# Internal
import network_monitor as nm
import packet_parser as pp

# CONSTANTS ================================

_ENDPOINT_URL = "opc.tcp://192.168.1.3:4841/net_traff_opcua/"
_NAMESPACE_URI = "urn:uct_eee_matrix:net_traff_opcua"
_BATCH_SIZE = 100 # size of buffer for OPC-UA nodes
_FLUSH_TIMEOUT = 5.0 # maximum time in seconds for a partially filled batch to wait, until it's flushed
_CHECK_INTERVAL = 0.5 # how often to check for timeouts when no packets arrive, in seconds
_STATS_WINDOW = 1.0 # time window in seconds for statistics calculations

# HELPER FUNCTIONS ================================

def _capture_worker(loop:asyncio.AbstractEventLoop, queue:asyncio.Queue, handler):
    """
    The worker to capture packets, running on a separate thread.
    It puts network packets and their channel into a queue,
    to be read in the main thread
    Args:
        loop (asyncio.AbstractEventLoop): The main loop
        queue (asyncio.Queue): The queue to put packet-channel values in
        handler (subprocess.Popen): The `dumpcap` handler from which the packet stream comes
    """
    try:
        # Get packet stream reader
        no_file, reader = pp.open_packet_source(stream=handler.stream)

        # Put packets in the queue
        for packet, channel in pp.iter_packets(reader):
            loop.call_soon_threadsafe(queue.put_nowait, (packet, channel))
    except Exception:
        print("Capture worker failed:", flush=True)
        traceback.print_exc() # full traceback, printed from this thread
    finally:
        try:
            loop.call_soon_threadsafe(queue.put_nowait, None) # "stream ended" notification
        except RuntimeError:
            pass # event loop already closed (normal during shutdown)

def _to_json(packet:pp.PacketInfo) -> str:
    """
    Converts one parsed packet into a compact JSON string.
    Missing values are kept as `null`; the client decides which defaults to use.
    Args:
        packet (PacketInfo): The packet information
    Returns:
        str: The packet as a JSON object (pure ASCII)
    """
    return json.dumps(asdict(packet), separators=(",", ":"))

# API FUNCTIONS ================================

async def main():
    # Create the capture worker thread
    loop = asyncio.get_running_loop() # main loop
    queue = asyncio.Queue() # queue to transfer files
    dumpcap_handler = nm.trusted_start(True) # handler for packet stream
    threading.Thread(target=_capture_worker, args=(loop, queue, dumpcap_handler), daemon=True).start()

    # Start OPC-UA server
    server = Server()
    await server.init()
    server.set_endpoint(_ENDPOINT_URL)
    idx = await server.register_namespace(_NAMESPACE_URI)

    # Create "Channels" folder
    packets_obj = await server.nodes.objects.add_object(idx, "Packets")
    buffers = {} # channel name -> list of JSON strings (placeholder batching)
    channel_var = {} # channel name -> variable node
    first_seen = {} # channel name -> time when the oldest buffered packet arrived
    for channel in pp.get_channels():
        buffers[channel] = []
        channel_var[channel] = await packets_obj.add_variable(
            idx,
            "pcap "+channel,
            ua.Variant([], ua.VariantType.String) # initially an empty array of strings
        )
    
    # Create "Network" folder
    network_obj = await server.nodes.objects.add_object(idx, "Network")
    network_bps = {} # channel name -> variable node (bits per second)
    for channel in pp.get_channels():
        network_bps[channel] = await network_obj.add_variable(
            idx,
            "kbps "+channel,
            0.0,
            ua.VariantType.Float
        )
    stats_tracker = pp.FlowTracker(window=_STATS_WINDOW) # tracker to accumulate statistics for the network traffic
    prev_stats_timestamp = time.monotonic() # last time the statistics were published

    async def flush(channel:str):
        """
        Publishes a channel's buffer (full or partial) as the node's new value,
        then empties the buffer
        Args:
            channel (str): The channel to flush
        """
        # Extract and empty the buffer
        batch = buffers[channel]
        buffers[channel] = []

        # Remove the first-seen value
        first_seen.pop(channel, None)

        # Publish
        if batch: # the batch has elements
            await channel_var[channel].write_value(ua.Variant(batch, ua.VariantType.String))
            print(f"Published {len(batch)} packets to channel '{channel}'")

    try:
        async with server:
            while True:
                # Wait for the next packet, but wake up regularly to check for timeouts
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=_CHECK_INTERVAL)
                except asyncio.TimeoutError:
                    item = False # no packet arrived before the timeout

                # Check if packet stream ended
                if item is None: # checks if packet stream ended, according to the capture-worker
                    print("Packet stream ended")
                    for channel in list(buffers.keys()):
                        await flush(channel) # flush the partial batches
                    break

                # Handle new packet
                if item is not False: # if a packet arrived in this iteration
                    packet, channel = item
                    
                    # Add the packet to the buffer
                    if not buffers[channel]: # first packet of a new batch
                        first_seen[channel] = time.monotonic()
                    buffers[channel].append(_to_json(packet))

                    # If the buffer is full
                    if len(buffers[channel]) >= _BATCH_SIZE:
                        await flush(channel)
                    
                    # Add to the statistcs tracker
                    stats_tracker.update(packet, channel)

                # Publish any batch whose oldest packet has waited too long
                now = time.monotonic()
                for channel, t0 in list(first_seen.items()):
                    if now - t0 >= _FLUSH_TIMEOUT:
                        await flush(channel)
                
                # Publish the statistics for each channel, if enough time has passed
                now = time.time()
                if now - prev_stats_timestamp >= _STATS_WINDOW:
                    snapshot = stats_tracker.snapshot(now)
                    for channel, stats in snapshot.items():
                        await network_bps[channel].write_value(ua.Variant(stats.bits_per_second/1000, ua.VariantType.Float))
                    prev_stats_timestamp = now

    finally:
        nm.stop_packet_capture(dumpcap_handler)

# MAIN ================================

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
