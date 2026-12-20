"""
Complyr Persistent Database Layer (SQLite)
Provides relational storage for NBFC Profiles, Regulatory Documents,
Clauses, Applicability Assessments, and Human Reviews with versioning.
"""

import os
import sqlite3
import json
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional, Tuple


DB_DIR = os.getenv(
    "APPLICABILITY_DATA_DIR",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data"),
)
DB_PATH = os.path.join(DB_DIR, "complyr.db")


def get_db_connection() -> sqlite3.Connection:
    os.makedirs(DB_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_database():
    """Initializes tables for Company Profiles, Regulations, Clauses, Assessments, and Reviews."""
    conn = get_db_connection()
    cursor = conn.cursor()

    # 1. Companies Table (NBFC Profiles)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS companies (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        registration_number TEXT,
        layer TEXT,
        is_deposit_taking INTEGER,
        asset_size_cr REAL,
        products_offered TEXT,
        digital_lending_enabled INTEGER,
        uses_lending_service_providers INTEGER,
        customer_types TEXT,
        geographies TEXT,
        business_activities TEXT,
        version INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """)

    # 2. Company Version History (Preserves previous profiles for past assessments)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS company_history (
        history_id INTEGER PRIMARY KEY AUTOINCREMENT,
        company_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        profile_snapshot TEXT NOT NULL,
        archived_at TEXT NOT NULL,
        FOREIGN KEY (company_id) REFERENCES companies (id) ON DELETE CASCADE
    )
    """)

    # 3. Regulations Table (Regulatory Documents)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS regulations (
        id TEXT PRIMARY KEY,
        circular_number TEXT NOT NULL,
        title TEXT NOT NULL,
        issuing_authority TEXT NOT NULL DEFAULT 'Reserve Bank of India (RBI)',
        department TEXT NOT NULL DEFAULT 'Department of Regulation',
        publication_date TEXT NOT NULL,
        effective_date TEXT NOT NULL,
        summary TEXT NOT NULL,
        source_url TEXT,
        document_url TEXT,
        is_demo_mode INTEGER NOT NULL DEFAULT 1,
        version INTEGER NOT NULL DEFAULT 1,
        document_scope_criteria TEXT,
        raw_text TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """)

    # 4. Regulation Clauses Table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS regulation_clauses (
        clause_id TEXT PRIMARY KEY,
        regulation_id TEXT NOT NULL,
        clause_number TEXT NOT NULL,
        heading TEXT NOT NULL,
        page_number INTEGER,
        text TEXT NOT NULL,
        criteria TEXT,
        is_ambiguous INTEGER NOT NULL DEFAULT 0,
        ambiguity_reason TEXT,
        exceptions TEXT,
        obligations TEXT,
        FOREIGN KEY (regulation_id) REFERENCES regulations (id) ON DELETE CASCADE
    )
    """)

    # 5. Assessments Table (Applicability Assessment Results & Evidence)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS assessments (
        assessment_id TEXT PRIMARY KEY,
        company_id TEXT NOT NULL,
        company_version INTEGER NOT NULL,
        company_name TEXT NOT NULL,
        regulation_id TEXT NOT NULL,
        regulation_version INTEGER NOT NULL,
        regulation_title TEXT NOT NULL,
        circular_number TEXT NOT NULL,
        is_demo_mode INTEGER NOT NULL DEFAULT 1,
        status TEXT NOT NULL,
        confidence_score REAL NOT NULL,
        confidence_level TEXT NOT NULL,
        short_summary TEXT NOT NULL,
        detailed_explanation TEXT NOT NULL,
        company_info_considered TEXT NOT NULL,
        conditions_satisfied TEXT NOT NULL,
        conditions_not_satisfied TEXT NOT NULL,
        missing_information TEXT NOT NULL,
        exceptions_considered TEXT NOT NULL,
        supporting_clauses TEXT NOT NULL,
        human_review_required INTEGER NOT NULL DEFAULT 0,
        human_review_status TEXT NOT NULL DEFAULT 'NOT_REQUIRED',
        reviewer_name TEXT,
        reviewer_comments TEXT,
        reviewed_at TEXT,
        assessed_at TEXT NOT NULL,
        FOREIGN KEY (company_id) REFERENCES companies (id) ON DELETE CASCADE,
        FOREIGN KEY (regulation_id) REFERENCES regulations (id) ON DELETE CASCADE
    )
    """)

    conn.commit()
    conn.close()


if __name__ == "__main__":
    init_database()
