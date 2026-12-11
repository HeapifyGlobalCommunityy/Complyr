"""
Complyr Repository Data Access Layer
Provides clean CRUD methods and transactions for SQLite database.
Handles company versioning, regulation versioning, assessment comparisons, and review workflows.
"""

import json
import sqlite3
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional

from compli_core.db.database import get_db_connection


_company_scope: ContextVar[Optional[str]] = ContextVar("applicability_company_scope", default=None)


class ComplyrRepository:
    """
    Data Access Object (DAO) for the Complyr platform.
    """

    # -------------------------------------------------------------------------
    # COMPANY PROFILES
    # -------------------------------------------------------------------------
    @staticmethod
    def get_companies() -> List[Dict[str, Any]]:
        conn = get_db_connection()
        company_scope = _company_scope.get()
        if company_scope is None:
            rows = conn.execute("SELECT * FROM companies ORDER BY name ASC").fetchall()
        else:
            rows = conn.execute("SELECT * FROM companies WHERE id = ? ORDER BY name ASC", (company_scope,)).fetchall()
        conn.close()
        return [ComplyrRepository._row_to_company(r) for r in rows]

    @staticmethod
    def get_company(company_id: str) -> Optional[Dict[str, Any]]:
        company_scope = _company_scope.get()
        if company_scope is not None and company_id != company_scope:
            return None
        conn = get_db_connection()
        row = conn.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone()
        conn.close()
        if not row:
            return None
        return ComplyrRepository._row_to_company(row)

    @staticmethod
    def create_company(data: Dict[str, Any]) -> Dict[str, Any]:
        company_scope = _company_scope.get()
        if company_scope is not None and data.get("id") != company_scope:
            raise PermissionError("Company profile ID does not match the linked tenant profile")
        conn = get_db_connection()
        try:
            now = datetime.now(timezone.utc).isoformat()
            cid = data["id"]
            conn.execute("""
            INSERT INTO companies (
                id, name, registration_number, layer, is_deposit_taking, asset_size_cr,
                products_offered, digital_lending_enabled, uses_lending_service_providers,
                customer_types, geographies, business_activities, version, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """, (
                cid,
                data.get("name", "Unnamed NBFC"),
                data.get("registration_number"),
                data.get("layer"),
                1 if data.get("is_deposit_taking") is True else (0 if data.get("is_deposit_taking") is False else None),
                data.get("asset_size_cr"),
                json.dumps(data.get("products_offered", [])),
                1 if data.get("digital_lending_enabled") is True else (0 if data.get("digital_lending_enabled") is False else None),
                1 if data.get("uses_lending_service_providers") is True else (0 if data.get("uses_lending_service_providers") is False else None),
                json.dumps(data.get("customer_types", [])),
                json.dumps(data.get("geographies", [])),
                json.dumps(data.get("business_activities", [])),
                now,
                now
            ))
            conn.commit()
            return ComplyrRepository.get_company(cid)
        finally:
            conn.close()

    @staticmethod
    def update_company(company_id: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        existing = ComplyrRepository.get_company(company_id)
        if not existing:
            return None

        conn = get_db_connection()
        now = datetime.now(timezone.utc).isoformat()
        old_version = existing.get("version", 1)
        new_version = old_version + 1

        # 1. Archive previous profile version in history table
        conn.execute("""
        INSERT INTO company_history (company_id, version, profile_snapshot, archived_at)
        VALUES (?, ?, ?, ?)
        """, (company_id, old_version, json.dumps(existing), now))

        # 2. Update current profile with incremented version
        conn.execute("""
        UPDATE companies SET
            name = ?,
            registration_number = ?,
            layer = ?,
            is_deposit_taking = ?,
            asset_size_cr = ?,
            products_offered = ?,
            digital_lending_enabled = ?,
            uses_lending_service_providers = ?,
            customer_types = ?,
            geographies = ?,
            business_activities = ?,
            version = ?,
            updated_at = ?
        WHERE id = ?
        """, (
            data.get("name", existing["name"]),
            data.get("registration_number", existing.get("registration_number")),
            data.get("layer", existing.get("layer")),
            1 if data.get("is_deposit_taking") is True else (0 if data.get("is_deposit_taking") is False else None),
            data.get("asset_size_cr", existing.get("asset_size_cr")),
            json.dumps(data.get("products_offered", existing.get("products_offered", []))),
            1 if data.get("digital_lending_enabled") is True else (0 if data.get("digital_lending_enabled") is False else None),
            1 if data.get("uses_lending_service_providers") is True else (0 if data.get("uses_lending_service_providers") is False else None),
            json.dumps(data.get("customer_types", existing.get("customer_types", []))),
            json.dumps(data.get("geographies", existing.get("geographies", []))),
            json.dumps(data.get("business_activities", existing.get("business_activities", []))),
            new_version,
            now,
            company_id
        ))
        conn.commit()
        conn.close()
        return ComplyrRepository.get_company(company_id)

    # -------------------------------------------------------------------------
    # REGULATORY DOCUMENTS & CLAUSES
    # -------------------------------------------------------------------------
    @staticmethod
    def get_regulations(mode: Optional[str] = None) -> List[Dict[str, Any]]:
        conn = get_db_connection()
        if mode == "DEMO":
            rows = conn.execute("SELECT * FROM regulations WHERE is_demo_mode = 1 ORDER BY publication_date DESC").fetchall()
        elif mode == "LIVE":
            rows = conn.execute("SELECT * FROM regulations WHERE is_demo_mode = 0 ORDER BY publication_date DESC").fetchall()
        else:
            rows = conn.execute("SELECT * FROM regulations ORDER BY publication_date DESC").fetchall()
        
        regulations = []
        for r in rows:
            reg = ComplyrRepository._row_to_regulation(r)
            clauses = conn.execute("SELECT * FROM regulation_clauses WHERE regulation_id = ? ORDER BY clause_number ASC", (reg["id"],)).fetchall()
            reg["clauses"] = [ComplyrRepository._row_to_clause(c) for c in clauses]
            regulations.append(reg)
            
        conn.close()
        return regulations

    @staticmethod
    def get_regulation(reg_id: str) -> Optional[Dict[str, Any]]:
        conn = get_db_connection()
        row = conn.execute("SELECT * FROM regulations WHERE id = ?", (reg_id,)).fetchone()
        if not row:
            conn.close()
            return None
        reg = ComplyrRepository._row_to_regulation(row)
        clauses = conn.execute("SELECT * FROM regulation_clauses WHERE regulation_id = ? ORDER BY clause_number ASC", (reg_id,)).fetchall()
        reg["clauses"] = [ComplyrRepository._row_to_clause(c) for c in clauses]
        conn.close()
        return reg

    @staticmethod
    def create_regulation(data: Dict[str, Any]) -> Dict[str, Any]:
        conn = get_db_connection()
        try:
            now = datetime.now(timezone.utc).isoformat()
            reg_id = data["id"]

            # Check duplicate
            existing = conn.execute("SELECT id FROM regulations WHERE id = ? OR circular_number = ?", (reg_id, data.get("circular_number"))).fetchone()
            if existing:
                raise ValueError(f"Regulatory document with ID '{reg_id}' or Circular No '{data.get('circular_number')}' already exists.")

            conn.execute("""
            INSERT INTO regulations (
                id, circular_number, title, issuing_authority, department, publication_date,
                effective_date, summary, source_url, document_url, is_demo_mode, version,
                document_scope_criteria, raw_text, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                reg_id,
                data["circular_number"],
                data["title"],
                data.get("issuing_authority", "Reserve Bank of India (RBI)"),
                data.get("department", "Department of Regulation"),
                data.get("publication_date", now[:10]),
                data.get("effective_date", now[:10]),
                data.get("summary", ""),
                data.get("source_url"),
                data.get("document_url"),
                1 if data.get("is_demo_mode", True) else 0,
                data.get("version", 1),
                json.dumps(data.get("document_scope_criteria", {})),
                data.get("raw_text", ""),
                now,
                now
            ))

            # Insert clauses
            for idx, clause in enumerate(data.get("clauses", [])):
                c_id = clause.get("clause_id") or f"{reg_id}-C{idx+1}"
                conn.execute("""
                INSERT INTO regulation_clauses (
                    clause_id, regulation_id, clause_number, heading, page_number,
                    text, criteria, is_ambiguous, ambiguity_reason, exceptions, obligations
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    c_id,
                    reg_id,
                    clause.get("clause_number", f"Clause {idx+1}"),
                    clause.get("heading", "Enforceable Requirement"),
                    clause.get("page_number", 1),
                    clause.get("text", ""),
                    json.dumps(clause.get("criteria", {})),
                    1 if clause.get("is_ambiguous") else 0,
                    clause.get("ambiguity_reason"),
                    json.dumps(clause.get("exceptions", [])),
                    json.dumps(clause.get("obligations", []))
                ))

            conn.commit()
            return ComplyrRepository.get_regulation(reg_id)
        finally:
            conn.close()

    @staticmethod
    def update_regulation_version(reg_id: str, new_version: int, updated_clauses: Optional[List[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
        conn = get_db_connection()
        now = datetime.now(timezone.utc).isoformat()
        conn.execute("UPDATE regulations SET version = ?, updated_at = ? WHERE id = ?", (new_version, now, reg_id))
        
        if updated_clauses:
            conn.execute("DELETE FROM regulation_clauses WHERE regulation_id = ?", (reg_id,))
            for clause in updated_clauses:
                conn.execute("""
                INSERT INTO regulation_clauses (
                    clause_id, regulation_id, clause_number, heading, page_number,
                    text, criteria, is_ambiguous, ambiguity_reason, exceptions, obligations
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    clause["clause_id"],
                    reg_id,
                    clause["clause_number"],
                    clause["heading"],
                    clause.get("page_number"),
                    clause["text"],
                    json.dumps(clause.get("criteria", {})),
                    1 if clause.get("is_ambiguous") else 0,
                    clause.get("ambiguity_reason"),
                    json.dumps(clause.get("exceptions", [])),
                    json.dumps(clause.get("obligations", []))
                ))

        conn.commit()
        conn.close()
        return ComplyrRepository.get_regulation(reg_id)

    # -------------------------------------------------------------------------
    # ASSESSMENTS & AUDIT HISTORY
    # -------------------------------------------------------------------------
    @staticmethod
    def save_assessment(assessment_data: Dict[str, Any]) -> Dict[str, Any]:
        company_scope = _company_scope.get()
        if company_scope is not None and assessment_data.get("company_id") != company_scope:
            raise ValueError("Assessment company does not match authenticated tenant")
        conn = get_db_connection()
        try:
            aid = assessment_data["assessment_id"]
            conn.execute("""
            INSERT OR REPLACE INTO assessments (
                assessment_id, company_id, company_version, company_name, regulation_id,
                regulation_version, regulation_title, circular_number, is_demo_mode, status,
                confidence_score, confidence_level, short_summary, detailed_explanation,
                company_info_considered, conditions_satisfied, conditions_not_satisfied,
                missing_information, exceptions_considered, supporting_clauses,
                human_review_required, human_review_status, reviewer_name, reviewer_comments,
                reviewed_at, assessed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                aid,
                assessment_data["company_id"],
                assessment_data.get("company_version", 1),
                assessment_data["company_name"],
                assessment_data["regulation_id"],
                assessment_data.get("regulation_version", 1),
                assessment_data["regulation_title"],
                assessment_data.get("circular_number", ""),
                1 if assessment_data.get("is_demo_mode", True) else 0,
                assessment_data["status"],
                assessment_data["confidence_score"],
                assessment_data["confidence_level"],
                assessment_data["short_summary"],
                assessment_data["detailed_explanation"],
                json.dumps(assessment_data.get("company_info_considered", {})),
                json.dumps(assessment_data.get("conditions_satisfied", [])),
                json.dumps(assessment_data.get("conditions_not_satisfied", [])),
                json.dumps(assessment_data.get("missing_information", [])),
                json.dumps(assessment_data.get("exceptions_considered", [])),
                json.dumps(assessment_data.get("supporting_clauses", [])),
                1 if assessment_data.get("human_review_required") else 0,
                assessment_data.get("human_review_status", "NOT_REQUIRED"),
                assessment_data.get("reviewer_name"),
                assessment_data.get("reviewer_comments"),
                assessment_data.get("reviewed_at"),
                assessment_data.get("assessed_at", datetime.now(timezone.utc).isoformat())
            ))
            conn.commit()
            return ComplyrRepository.get_assessment(aid)
        finally:
            conn.close()

    @staticmethod
    def get_assessments() -> List[Dict[str, Any]]:
        conn = get_db_connection()
        company_scope = _company_scope.get()
        if company_scope is None:
            rows = conn.execute("SELECT * FROM assessments ORDER BY assessed_at DESC").fetchall()
        else:
            rows = conn.execute("SELECT * FROM assessments WHERE company_id = ? ORDER BY assessed_at DESC", (company_scope,)).fetchall()
        conn.close()
        return [ComplyrRepository._row_to_assessment(r) for r in rows]

    @staticmethod
    def get_assessment(assessment_id: str) -> Optional[Dict[str, Any]]:
        conn = get_db_connection()
        company_scope = _company_scope.get()
        if company_scope is None:
            row = conn.execute("SELECT * FROM assessments WHERE assessment_id = ?", (assessment_id,)).fetchone()
        else:
            row = conn.execute("SELECT * FROM assessments WHERE assessment_id = ? AND company_id = ?", (assessment_id, company_scope)).fetchone()
        conn.close()
        if not row:
            return None
        return ComplyrRepository._row_to_assessment(row)

    @staticmethod
    def get_assessments_for_company(company_id: str) -> List[Dict[str, Any]]:
        company_scope = _company_scope.get()
        if company_scope is not None and company_id != company_scope:
            return []
        conn = get_db_connection()
        rows = conn.execute("SELECT * FROM assessments WHERE company_id = ? ORDER BY assessed_at DESC", (company_id,)).fetchall()
        conn.close()
        return [ComplyrRepository._row_to_assessment(r) for r in rows]

    @staticmethod
    def submit_human_review(assessment_id: str, reviewer_name: str, reviewer_comments: str, final_status: Optional[str] = None) -> Optional[Dict[str, Any]]:
        conn = get_db_connection()
        now = datetime.now(timezone.utc).isoformat()
        company_scope = _company_scope.get()
        where = "assessment_id = ?"
        params = [assessment_id]
        if company_scope is not None:
            where += " AND company_id = ?"
            params.append(company_scope)
        
        if final_status:
            query = f"""
            UPDATE assessments SET
                status = ?,
                human_review_status = 'REVIEWED',
                reviewer_name = ?,
                reviewer_comments = ?,
                reviewed_at = ?
            WHERE {where}
            """
            conn.execute(query, (final_status, reviewer_name, reviewer_comments, now, *params))
        else:
            query = f"""
            UPDATE assessments SET
                human_review_status = 'REVIEWED',
                reviewer_name = ?,
                reviewer_comments = ?,
                reviewed_at = ?
            WHERE {where}
            """
            conn.execute(query, (reviewer_name, reviewer_comments, now, *params))
        
        conn.commit()
        conn.close()
        return ComplyrRepository.get_assessment(assessment_id)

    @staticmethod
    def get_pending_reviews() -> List[Dict[str, Any]]:
        conn = get_db_connection()
        company_scope = _company_scope.get()
        if company_scope is None:
            rows = conn.execute("""
        SELECT * FROM assessments 
        WHERE human_review_required = 1 AND human_review_status != 'REVIEWED'
        ORDER BY assessed_at DESC
        """).fetchall()
        else:
            rows = conn.execute("""
        SELECT * FROM assessments
        WHERE company_id = ? AND human_review_required = 1 AND human_review_status != 'REVIEWED'
        ORDER BY assessed_at DESC
        """, (company_scope,)).fetchall()
        conn.close()
        return [ComplyrRepository._row_to_assessment(r) for r in rows]

    # -------------------------------------------------------------------------
    # ROW SERIALIZERS
    # -------------------------------------------------------------------------
    @staticmethod
    def _row_to_company(row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["is_deposit_taking"] = True if d["is_deposit_taking"] == 1 else (False if d["is_deposit_taking"] == 0 else None)
        d["digital_lending_enabled"] = True if d["digital_lending_enabled"] == 1 else (False if d["digital_lending_enabled"] == 0 else None)
        d["uses_lending_service_providers"] = True if d["uses_lending_service_providers"] == 1 else (False if d["uses_lending_service_providers"] == 0 else None)
        d["products_offered"] = json.loads(d["products_offered"]) if d["products_offered"] else []
        d["customer_types"] = json.loads(d["customer_types"]) if d["customer_types"] else []
        d["geographies"] = json.loads(d["geographies"]) if d["geographies"] else []
        d["business_activities"] = json.loads(d["business_activities"]) if d["business_activities"] else []
        return d

    @staticmethod
    def _row_to_regulation(row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["is_demo_mode"] = bool(d["is_demo_mode"])
        d["document_scope_criteria"] = json.loads(d["document_scope_criteria"]) if d["document_scope_criteria"] else {}
        return d

    @staticmethod
    def _row_to_clause(row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["is_ambiguous"] = bool(d["is_ambiguous"])
        d["criteria"] = json.loads(d["criteria"]) if d["criteria"] else {}
        d["exceptions"] = json.loads(d["exceptions"]) if d["exceptions"] else []
        d["obligations"] = json.loads(d["obligations"]) if d["obligations"] else []
        return d

    @staticmethod
    def _row_to_assessment(row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["is_demo_mode"] = bool(d["is_demo_mode"])
        d["human_review_required"] = bool(d["human_review_required"])
        d["company_info_considered"] = json.loads(d["company_info_considered"]) if d["company_info_considered"] else {}
        d["conditions_satisfied"] = json.loads(d["conditions_satisfied"]) if d["conditions_satisfied"] else []
        d["conditions_not_satisfied"] = json.loads(d["conditions_not_satisfied"]) if d["conditions_not_satisfied"] else []
        d["missing_information"] = json.loads(d["missing_information"]) if d["missing_information"] else []
        d["exceptions_considered"] = json.loads(d["exceptions_considered"]) if d["exceptions_considered"] else []
        d["supporting_clauses"] = json.loads(d["supporting_clauses"]) if d["supporting_clauses"] else []
        return d
