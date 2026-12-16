#!/usr/bin/env python3
"""
packet_parser.py

MATRIX Testbed - Network Traffic OPC-UA Server

OVERVIEW
    This module converts a file or stream of network packets
    into values that can be converted to OPC-UA nodes. It also
    groups the packets into channels (source and destination
    combinations), where the list of channels is defined as a
    constant inside the source code. It does so by extracting
    the packet parameters using `dpkt`, and returning the packet
    information along with the name of its corresponding channel.

CLI USAGE
    To run this module on a `.pcap` file, you can use:
        python packet_parser.py --file pcap_file_path | recipient_program
    
    A stream of packets can be piped into this module:
        packet_stream | python packet_parser.py | recipient_program
    
    The `recipient_program` must expect JSON strings, in the format shown below:
    {
        "channel" (str): ...,
        "packet": {
            "timestamp" (float): ...,
            "length " (int): ...,
            "src_mac" (str): ...,
            "dst_mac" (str): ...,
            "src_name" (str): ...,
            "dst_name" (str): ...,
            "src_ip" (str): ...,
            "dst_ip" (str): ...,
            "protocol" (str): ...,
            "src_port" (int): ...,
            "dst_port" (int): ...,
        }
    }

MODULE USAGE
    To run this module as an import for another Python program, use these functions:

    `def get_channels`
        Gets the list of possible channels
        Returns:
            list[str]: The possible channel names
    
    `open_packet_source`
        Opens a packet source and wraps it in a `dpkt` reader.
        If no arguments are given, it the source is stdin
        Args:
            path (str|None): A pcap/pcapng file
            stream (BinaryIO|None): An already open binary stream. Live streams must be classic pcap, not pcapng
        Returns:
            tuple[BinaryIO,dpkt.pcap.UniversalReader]: (the open file/stream object, the dpkt reader). Close the file when done

    `iter_packets`
        Yields a `PacketInfo` and channel `str` for every parseable packet in a `dpkt` reader
        Args:
            reader: The `dpkt` reader
        Yields:
            Iterator[tuple[PacketInfo,str]]: The parseable packets and their channel, from the reader
    
    You can also make use of the `FlowTracker` class to get general statistics about the traffic of each channel.
    This class currently supports the following statistics:
    - bits_per_second
    - packets_per_second
    - total_bytes
    - total_packets

    An example, when using `network_monitor.py`, is shown below
    ```
    import time
    import network_monitor as nm
    import packet_parser as pp

    handler = nm.start_packet_capture(iface, "results/run1.pcap", "results/run1_dumpcap.log", stream=True) # get live packet stream
    no_file, reader = pp.open_packet_source(stream=handler.stream) # handler.stream is the tee'd `dumpcap` stdout
    print("Channels: ", ", ".join(pp.get_channels()))
    tracker = pp.FlowTracker(window=1.0)

    try:
        for packet, channel in pp.iter_packets(reader):
            # This loop blocks until a packet is available
            tracker.update(packet, channel)
            # Print some packet information
            print(channel, packet.timestamp, packet.length)
            # Print the updated flow information
            for channel, stats in tracker.snapshot(now=time.time()).items():
                print(channel, f"{stats.bits_per_second/1e3:.1f} kbit/s")
    except KeyboardInterrupt:
        pass
    finally:
        nm.stop_packet_capture(handler)
        # Note that `no_file` isn't a file pointer, so it doesn't have to be closed
    ```

Author : MATRIX / Intelligent Connectivity Group - UCT
"""
         
# IMPORTS ================================

# External
import argparse
import json
import socket
import sys
from dataclasses import asdict, dataclass
import ipaddress
from typing import BinaryIO, Iterator
import dpkt
import threading
from collections import deque

# TYPES ================================

@dataclass(frozen=True)
class _Endpoint:
    """
    Data Class to describe a networking endpoint.
    An Endpoint matches if it has the correct IP or MAC address
    """
    name:str
    ip:str = None
    mac:str = None  # lowercase, colon-separated: "aa:bb:cc:dd:ee:ff"

@dataclass
class PacketInfo:
    """
    The fields extracted from one packet
    """
    timestamp:float # capture time, seconds since epoch
    length:int # bytes on the wire (Ethernet frame)
    src_mac:str
    dst_mac:str
    src_name:str = None # endpoint name, filled in by `classify`
    dst_name:str = None # endpoint name, filled in by `classify`
    src_ip:str = None
    dst_ip:str = None
    protocol:str = "other" # "tcp" / "udp" / "icmp" / "arp" / "other"
    src_port:int = None
    dst_port:int = None

@dataclass
class ChannelStats:
    """
    Traffic statistics for one channel (both directions combined).
    Rates are averaged over the `FlowTracker`'s sliding window
    """
    bits_per_second:float = 0.0
    packets_per_second:float = 0.0
    total_bytes:int = 0 # since the tracker was created
    total_packets:int = 0 # since the tracker was created

# CONSTANTS ================================

# Device names
_NAME_SCADA = "SCADA"
_NAME_MIDDLEWARE_NIC1 = "Middleware NIC1"
_NAME_MIDDLEWARE_NIC2 = "Middleware NIC2"
_NAME_SWITCH = "Switch"
_NAME_SIEMENS = "Siemens PLC"
_NAME_ALLEN_BRADLEY = "Allen-Bradley PLC"
_NAME_SCHNEIDER = "Schneider PLC"

# Known endpoints
_ENDPOINTS:list[_Endpoint] = [
    _Endpoint(_NAME_SCADA, ip="192.168.100.0/24"),
    _Endpoint(_NAME_MIDDLEWARE_NIC1, ip="192.168.50.40"),
    _Endpoint(_NAME_MIDDLEWARE_NIC2, ip="192.168.100.10"),
    _Endpoint(_NAME_SWITCH, ip="192.168.1.2"),
    _Endpoint(_NAME_SCHNEIDER, ip="192.168.50.50"),
    _Endpoint(_NAME_ALLEN_BRADLEY, ip="192.168.50.20"),
    _Endpoint(_NAME_SIEMENS, ip="192.168.50.10"),
]

# Network channels (order doesn't matter)
_CHANNELS:list[tuple[str,str]] = [
    (_NAME_SCADA, _NAME_MIDDLEWARE_NIC2),
    (_NAME_MIDDLEWARE_NIC1, _NAME_SCHNEIDER),
    (_NAME_MIDDLEWARE_NIC1, _NAME_ALLEN_BRADLEY),
    (_NAME_MIDDLEWARE_NIC1, _NAME_SIEMENS),
    (_NAME_SIEMENS, _NAME_ALLEN_BRADLEY),
    (_NAME_ALLEN_BRADLEY, _NAME_SCHNEIDER),
]
_UNKNOWN_CHANNEL:str = "Unknown"

# Channel look-up dict
_CHANNEL_LOOKUP:dict[frozenset,str] = {}
for pair in _CHANNELS:
    _CHANNEL_LOOKUP[frozenset(pair)] = f"{pair[0]} - {pair[1]}"

# Protocol names
_PROTO_NAMES = {
    dpkt.ip.IP_PROTO_TCP: "tcp",
    dpkt.ip.IP_PROTO_UDP: "udp",
    dpkt.ip.IP_PROTO_ICMP: "icmp",
}

# HELPER FUNCTIONS ================================

def _get_args() -> argparse.Namespace:
    """
    Builds a parser and parses the command-line arguments,
    using the `argparse` package.
    Returns:
        argparse.Namespace: The arguments form the CLI
    """
    parser = argparse.ArgumentParser(description="MATRIX packet parser.")
    parser.add_argument("--file", default=None, help=
        "pcap/pcapng file to read (default: read a packet stream from stdin)"
    )
    return parser.parse_args()

def _format_mac(raw:bytes) -> str:
    """
    Converts a MAC address from bytes to a string
    Args:
        raw (bytes): The raw bytes
    Returns:
        str: A readable string
    """
    segments = []
    for byte in raw:
        segments.append(f"{byte:02x}")
    return ":".join(segments)

def _format_ip(raw:bytes) -> str:
    """
    Converts an IP address from bytes to a string
    Args:
        raw (bytes): The raw bytes
    Returns:
        str: A readable string
    """
    return socket.inet_ntoa(raw)

def _match_endpoint(ip:str|None, mac:str) -> str|None:
    """
    Gets the name of an endpoint using the IP or MAC address
    Args:
        ip (str|None): The IP address of the endpoint being searched for
        mac (str): The MAC address of the endpoint being searched for
    Returns:
        str|None: The name of the endpoint
    """
    # Initialize best match
    best, best_len = None, -1

    # Iterate to find best match
    for endpoint in _ENDPOINTS:
        # Compare MAC address, which'll be an instant best match
        if endpoint.mac and endpoint.mac == mac:
            return endpoint.name

        # Compare IP address
        if endpoint.ip and ip: # if the IP addresses exist
            net = ipaddress.ip_network(endpoint.ip, strict=False) # "x.x.x.x" becomes a /32
            if ipaddress.ip_address(ip) in net and net.prefixlen > best_len: # if the IP address exists within the subnet, and this match is better
                best = endpoint.name
                best_len = net.prefixlen
    
    # Return best match
    return best

def _classify(info:PacketInfo) -> str:
    """
    Fills the source and destination name,
    and gets the name of the channel that this packet belongs to
    Args:
        PacketInfo: The packet to classify
    Returns:
        str: The name of the channel
    """
    # Assume names were matched successfully
    success = True

    # Get the source and destination names
    info.src_name = _match_endpoint(info.src_ip, info.src_mac)
    if info.src_name is None:
        info.src_name = ""
        success = False
    info.dst_name = _match_endpoint(info.dst_ip, info.dst_mac)
    if info.dst_name is None:
        info.dst_name = ""
        success = False

    # If the names were matched successfully, get the channel
    if success:
        channel = _CHANNEL_LOOKUP.get(frozenset((info.src_name, info.dst_name)))
        if channel is None:
            return _UNKNOWN_CHANNEL
        else:
            return channel
    
    # The name matching was unsuccessful
    return _UNKNOWN_CHANNEL

def _parse_packet(timestamp:float, buffer:bytes) -> tuple[PacketInfo,str]|None:
    """
    Extracts the relevant fields from one raw Ethernet frame
    Args:
        timestamp (float): Time since epoch in seconds
        buffer (bytes): Buffer of packet bytes
    Returns:
        tuple[PacketInfo,str]|None: (Information about the packet, The channel is belongs to)
    """
    # Try to parse into ethernet object
    try:
        eth = dpkt.ethernet.Ethernet(buffer)
    except (dpkt.UnpackError, dpkt.NeedData):
        return None

    # Initialise packet information
    info = PacketInfo(
        timestamp=float(timestamp),
        length=len(buffer),
        src_mac=_format_mac(eth.src),
        dst_mac=_format_mac(eth.dst),
    )

    # Set other members of the packet information
    if isinstance(eth.data, dpkt.ip.IP): # if the data uses IP
        ip = eth.data
        info.src_ip = _format_ip(ip.src)
        info.dst_ip = _format_ip(ip.dst)
        info.protocol = _PROTO_NAMES.get(ip.p, f"ip_{ip.p}")
        if isinstance(ip.data, (dpkt.tcp.TCP, dpkt.udp.UDP)): # if the protocol is TCP or UDP
            info.src_port = ip.data.sport
            info.dst_port = ip.data.dport
    elif isinstance(eth.data, dpkt.arp.ARP): #if the data uses ARP
        info.protocol = "arp"

    # Classify the packet
    channel = _classify(info)

    # Return
    return (info, channel)

# API FUNCTIONS ================================

def get_channels() -> list[str]:
    """
    Gets the list of possible channels
    Returns:
        list[str]: The possible channel names
    """
    return list(_CHANNEL_LOOKUP.values())+[_UNKNOWN_CHANNEL]

def open_packet_source(path:str|None=None, stream:BinaryIO|None=None) -> tuple[BinaryIO,dpkt.pcap.UniversalReader]:
    """
    Opens a packet source and wraps it in a `dpkt` reader.
    If no arguments are given, it the source is stdin
    Args:
        path (str|None): A pcap/pcapng file
        stream (BinaryIO|None): An already open binary stream. Live streams must be classic pcap, not pcapng
    Returns:
        tuple[BinaryIO,dpkt.pcap.UniversalReader]: (the open file/stream object, the dpkt reader). Close the file when done
    """
    if path:
        file = open(path, "rb")
    elif stream is not None:
        file = stream
    else:
        file = sys.stdin.buffer
    # UniversalReader auto-detects classic pcap vs pcapng
    return (file, dpkt.pcap.UniversalReader(file))

def iter_packets(reader) -> Iterator[tuple[PacketInfo,str]]:
    """
    Yields a `PacketInfo` and channel `str` for every parseable packet in a `dpkt` reader
    Args:
        reader: The `dpkt` reader
    Yields:
        Iterator[tuple[PacketInfo,str]]: The parseable packets and their channel, from the reader
    """
    for timestamp, buffer in reader:
        info_channel = _parse_packet(timestamp, buffer)
        if info_channel is not None:
            yield info_channel
# FLOW TRACKING ================================

class FlowTracker:
    """
    Tracks the traffic throughput of each channel over a sliding time window.
    Feed it every packet from `iter_packets` with `update`, and read the rates with `snapshot`.
    Rates use the packets' capture timestamps rather than the wall clock,
    so a replayed pcap file gives the same rates as the live capture did.
    `update` and `snapshot` may be called from different threads
    """
    def __init__(self, window:float=1.0):
        """
        Args:
            window (float): Length of the sliding window, in seconds. A longer window gives smoother rates that react more slowly
        """
        if window <= 0:
            raise ValueError("window must be positive")
        self._window = float(window)
        self._lock = threading.Lock()
        self._latest:float|None = None # newest timestamp seen on any channel
        self._recent:dict[str,deque[tuple[float,int]]] = {} # channel -> (timestamp, bytes) of packets inside the window
        
        # Statistics for each channel
        self._window_bytes:dict[str,int] = {} # channel -> bytes inside the window
        self._total_bytes:dict[str,int] = {}
        self._total_packets:dict[str,int] = {}
        for channel in get_channels(): # every known channel reports, even before its first packet
            self._add_channel(channel)

    def _add_channel(self, channel:str):
        """
        Creates empty counters for a channel
        Args:
            channel (str): The channel name
        """
        self._recent[channel] = deque()
        self._window_bytes[channel] = 0
        self._total_bytes[channel] = 0
        self._total_packets[channel] = 0

    def _evict(self, channel:str, now:float):
        """
        Drops a channel's packets that have fallen out of the window
        Args:
            channel (str): The channel name
            now (float): The current time, in seconds since epoch
        """
        # Extract the channel's queue
        recent = self._recent[channel]
        
        # Drop packets that are older than the window
        cutoff = now - self._window
        while recent and recent[0][0] <= cutoff: # while the oldest packet is older than the window
            timestamp, length = recent.popleft() # pop the oldest packet
            self._window_bytes[channel] -= length # update the window's byte count

    def update(self, info:PacketInfo, channel:str):
        """
        Records one packet
        Args:
            info (PacketInfo): The packet, as yielded by `iter_packets`
            channel (str): Its channel, as yielded by `iter_packets`
        """
        with self._lock:
            # Add channel if needed
            if channel not in self._recent:
                self._add_channel(channel)
            
            # Update statistics
            if self._latest is None or info.timestamp > self._latest:
                self._latest = info.timestamp
            self._total_bytes[channel] += info.length
            self._total_packets[channel] += 1

            # A packet already older than the window (badly out of order) only counts towards the totals
            if info.timestamp > self._latest - self._window:
                self._recent[channel].append((info.timestamp, info.length))
                self._window_bytes[channel] += info.length
            self._evict(channel, self._latest)

    def snapshot(self, now:float|None=None) -> dict[str,ChannelStats]:
        """
        Gets the current statistics of every channel
        Args:
            now (float|None): The current time, in seconds since epoch.
                For a live capture, pass `time.time()` so that a channel's rate falls to 0 when it goes quiet.
                Leave it as None for a pcap file, where the newest packet's timestamp is used
        Returns:
            dict[str,ChannelStats]: Channel name -> its statistics
        """
        with self._lock:
            # Default the current time if needed
            if now is None:
                now = self._latest
            
            # Determine the statistics for each channel
            stats = {}
            for channel in self._recent:
                # Evict packets
                if now is not None:
                    self._evict(channel, now)
                
                # Compute the statistics
                stats[channel] = ChannelStats(
                    bits_per_second = self._window_bytes[channel] * 8 / self._window,
                    packets_per_second = len(self._recent[channel]) / self._window,
                    total_bytes = self._total_bytes[channel],
                    total_packets = self._total_packets[channel],
                )
            return stats

# MAIN ================================

if __name__ == "__main__":
    args = _get_args()
    file, reader = open_packet_source(args.file)
    try:
        for packet, channel in iter_packets(reader):
            print(json.dumps({"channel":channel, "packet":asdict(packet)}), flush=True)
    except (KeyboardInterrupt, BrokenPipeError):
        pass
    finally:
        if args.file:
            file.close()
