"""Read-only connection to the stationscraper MySQL database (raw scraped data)."""
import os

import mysql.connector
import pandas as pd
from dotenv import load_dotenv

load_dotenv()


def get_connection():
    return mysql.connector.connect(
        host=os.environ["SOURCE_DB_HOST"],
        port=int(os.environ.get("SOURCE_DB_PORT", 3306)),
        user=os.environ["SOURCE_DB_USER"],
        password=os.environ.get("SOURCE_DB_PASSWORD", ""),
        database=os.environ["SOURCE_DB_NAME"],
    )


def read_table(table_name: str) -> pd.DataFrame:
    with get_connection() as conn:
        return pd.read_sql(f"SELECT * FROM `{table_name}`", conn)


def read_query(sql: str, params: tuple = ()) -> pd.DataFrame:
    with get_connection() as conn:
        return pd.read_sql(sql, conn, params=params)
