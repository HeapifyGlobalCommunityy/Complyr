from __future__ import annotations

import re


class ExactCitationVerifier:
    """Offline verifier for literal source reproduction; it makes no entailment claims."""

    model_name = "local-exact-citation-check-v1"

    async def complete_json(self, system: str, user: str) -> dict:
        if "split a compliance answer" in system:
            answer = user.split("ANSWER:\n", 1)[-1].split("\n\nCITATIONS:", 1)[0]
            refs = re.findall(r"^- (.+?) / (.+?)$", user, re.M)
            claims = []
            for index, text in enumerate(line.strip() for line in answer.splitlines() if line.strip()):
                if index >= len(refs):
                    claims.append({"text": text, "kind": "regulatory"})
                else:
                    doc_id, clause_id = refs[index]
                    claims.append({"text": text, "kind": "regulatory",
                                   "document_id": doc_id, "clause_id": clause_id})
            return {"claims": claims}
        if "decide if the SOURCE alone supports the claim" in system:
            claim = user.split("CLAIM:\n", 1)[-1].split("\n\nSOURCE:", 1)[0].strip()
            source = user.split("\n\nSOURCE:\n", 1)[-1].strip()
            normalized_claim = " ".join(claim.split()).casefold()
            normalized_source = " ".join(source.split()).casefold()
            supported = bool(normalized_claim) and normalized_claim in normalized_source
            return {"status": "supported" if supported else "not_found",
                    "reason": "Exact normalized source text match" if supported else "No exact source text match"}
        return {}
