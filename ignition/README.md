# MATRIX-ICS-TESTBED - Ignition

# Table of Contents
- [Overview](#overview)
- [File Tree](#file-tree)
- [Modules](#modules)
    - [Clear Database](#clear-database)

# Overview
Inductive Automation's Ignition is a primary component of the SCADA layer. The software is used for the HMI and historian.

With the way the HMI and historian have been implemented, Ignition needs addresses to particular files, such as a database. Some assets (example: images) may also be used in Ignition, but are stored in Ignition's dedicated directories. Those files and assets, backup files, and other tools to mange Ignition resources, are stored in this directory of this repository.

# File Tree
```
ignition/
┣━ backups/ # backup files of what's stored in Ignition
┃   ┣━ addGraph.py.bak # script for message handler to add graphs
┃   ┣━ graph_transform_script.py.bak # script for transforming data to display graphs
┃   ┣━ packet_gatling.jy.bak # library script used to parse network logs
┃   ┣━ removeGraph.py.bak # script for message handler to remove graphs
┃   ┗━ stylesheet.css.bak # custom CSS overrides
┣━ graphics/ # graphical resources
┣━ clear_db.py # clears tables from the database
┣━ matrix_historian_sqlite.db # the database used by the Historian (git-excluded)
┣━ README.md # this file
┗━ requirements_ignition.txt # python dependencies for some of the modules here
```

# Modules
| File Name | Local Dependencies | Purpose |
| :-- | :-- | :-- |
| `clear_db.py` | None | Clears tables from the database |

---

## Clear Database
### Overview
This module clears the `packet_capture` table from the `matrix_historian_sqlite.db` database by default, but can clear the data in other tables as well.

### CLI Usage
To run this module independently, use:
```bash
python clear_db.py
```
The optional flags for the invocation are:
| Flag | Description |
| :-- | :-- |
| `-t` | the specific table to clear, as opposed to defaulting to `packet_capture` |
| `-c` | (no argument) counts the number of entries in a table instead |
| `-l` | (no argument) lists all tables in the database instead. Supersedes `-c` |

### Module Usage
To run this module as an import for another Python program, use these functions:

```python
def clear_table(table:str=_PACKET_CAPTURE_TABLE) -> int:
    """
    Clears any table from the database (use with great caution)
    Args:
        table (str): The name of the table to clear
    Returns:
        int: The number of rows deleted
    """
    ...
```

```python
def clear_packet_capture():
    """
    Clears the `packet_capture` database in the table
    """
    ...
```

```python
def count_rows(table:str=_PACKET_CAPTURE_TABLE) -> int:
    """
    Counts the number of rows in any table
    Args:
        table (str): The name of the table to count rows in
    Returns:
        int: The number of rows
    """
    ...
```

```python
def list_tables() -> list[str]:
    """
    Lists all tables in the database
    Returns:
        list[str]: A list of table names
    """
    ...
```
