#!/usr/bin/env python3
"""
clear_db.py

MATRIX Testbed - Ignition

OVERVIEW
    This module clears the `packet_capture` table from
    the `matrix_historian_sqlite.db` database by default,
    but can clear the data in other tables as well.

CLI USAGE
    To run this module independently, use:
        python clear_db.py

    The optional flags for the invocation are:
    - -t : the specific table to clear, as opposed to defaulting to `packet_capture`
    - -c : (no argument) counts the number of entries in a table instead
    - -l : (no argument) lists all tables in the database instead. Supersedes `-c`

MODULE USAGE
    To run this module as an import for another Python program, use these functions:

    `clear_table`
        Clears any table from the database (use with great caution)
        Args:
            table (str): The name of the table to clear
        Returns:
            int: The number of rows deleted

    `clear_packet_capture`
        Clears the `packet_capture` database in the table
    
    `count_rows`
        Counts the number of rows in any table
        Args:
            table (str): The name of the table to count rows in
        Returns:
            int: The number of rows
    
    `list_tables`
        Lists all tables in the database
        Returns:
            list[str]: A list of table names

Author : MATRIX / Intelligent Connectivity Group - UCT
"""

# IMPORTS ================================

# External
import argparse
import psycopg

# Internal
from secrets import DB_PASSWORD

# CONSTANTS ================================

_PACKET_CAPTURE_TABLE = "packet_capture"
_CONN_PARAMS = {
    "dbname": "matrix_historian_db",
    "user": "postgres",
    "password": DB_PASSWORD,
    "host": "192.168.100.2",
    "port": "5432"
}

# HELPER FUNCTIONS ================================

def _get_args() -> argparse.Namespace:
    """
    Builds a parser and parses the command-line arguments,
    using the `argparse` package.
    Returns:
        argparse.Namespace: The arguments form the CLI
    """
    parser = argparse.ArgumentParser(description="Ignition Historian table clearer.")
    parser.add_argument("-t", default=_PACKET_CAPTURE_TABLE, help=
        "name of target table to clear"
    )
    parser.add_argument("-c", action="store_true", help=
        "counts the number of entries in a table instead"
    )
    parser.add_argument("-l", action="store_true", help=
        "lists all tables in the database instead. Supersedes `-c`"
    )
    return parser.parse_args()

# API FUNCTIONS ================================

def clear_table(table:str=_PACKET_CAPTURE_TABLE) -> int:
    """
    Clears any table from the database (use with great caution)
    Args:
        table (str): The name of the table to clear
    Returns:
        int: The number of rows deleted
    """
    try:
        try:
            
            # Validate
            with psycopg.connect(**_CONN_PARAMS) as conn:
                # Get cursor
                cursor = conn.cursor()
                
                # Get all table names
                cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname='public';")
                table_names = [row[0] for row in cursor.fetchall()]
                
                # Validate
                if table not in table_names:
                    return 0

            # Delete entries
            with psycopg.connect(**_CONN_PARAMS) as conn:
                # Get a cursor
                cursor = conn.cursor()

                # Delete all rows from the table
                cursor.execute(f"DELETE FROM {table}")
                
                # Return number of entries deleted
                return cursor.rowcount
            
            # Reduce file size
            with psycopg.connect(**_CONN_PARAMS) as conn:
                cursor = conn.cursor()
                cursor.execute("VACUUM")
            
        except KeyboardInterrupt:
            return -1
    except Exception as e:
        print(f"An error occured:\n{e}")
        return -1

def clear_packet_capture():
    """
    Clears the `packet_capture` database in the table
    """
    return clear_table()

def count_rows(table:str=_PACKET_CAPTURE_TABLE) -> int:
    """
    Counts the number of rows in any table
    Args:
        table (str): The name of the table to count rows in
    Returns:
        int: The number of rows
    """
    # Validate
    with psycopg.connect(**_CONN_PARAMS) as conn:
        # Get cursor
        cursor = conn.cursor()
        
        # Get all table names
        cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname='public';")
        table_names = [row[0] for row in cursor.fetchall()]
        
        # Validate
        if table not in table_names:
            return 0
    
    # Count entries
    with psycopg.connect(**_CONN_PARAMS) as conn:
        # Get cursor
        cursor = conn.cursor()
        
        # Count rows
        cursor.execute(f"SELECT COUNT(*) FROM {table}")
        
        # Extract count
        return cursor.fetchone()[0]

def list_tables() -> list[str]:
    """
    Lists all tables in the database
    Returns:
        list[str]: A list of table names
    """
    with psycopg.connect(**_CONN_PARAMS) as conn:
        # Get cursor
        cursor = conn.cursor()
        
        # Get all table names
        cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname='public';")
        table_names = [row[0] for row in cursor.fetchall()]
        
        return table_names

# MAIN ================================

if __name__ == "__main__":
    # Get arguments from CLI
    args = _get_args()
    
    # If listing tables
    if args.l:
        tables = list_tables()
        print("Tables in the database: ", end="")
        print(", ".join(tables))

    # If counting rows
    elif args.c:
        row_count = count_rows(args.t)
        print(f"Number of rows: {row_count}")
    
    # If clearing only specific table
    else:
        del_entries = clear_table(args.t)
        print(f"Deleted {del_entries} entries")
