"""
Complyr Application Launcher (FastAPI Edition)
Starts the Complyr compliance dashboard, OpenAPI Swagger documentation,
and REST API on port 5000 using Uvicorn.
"""

import sys
import os
import uvicorn

# Add root directory to PYTHONPATH
root_dir = os.path.dirname(os.path.abspath(__file__))
if root_dir not in sys.path:
    sys.path.insert(0, root_dir)

from web.app import app

if __name__ == "__main__":
    print("=" * 75)
    print(" COMPLYR — Regulatory Applicability Assessment System (FastAPI Edition)")
    print(" Compliance Operating System for Indian NBFCs (Reserve Bank of India)")
    print("=" * 75)
    print(" Server is starting via Uvicorn ASGI...")
    print(" • Web Dashboard:              http://127.0.0.1:5000")
    print(" • Interactive Swagger Docs:   http://127.0.0.1:5000/docs")
    print(" • Interactive ReDoc Docs:     http://127.0.0.1:5000/redoc")
    print(" • OpenAPI JSON Schema:        http://127.0.0.1:5000/openapi.json")
    print(" Press Ctrl+C to stop the server.")
    print("=" * 75)
    uvicorn.run(app, host="127.0.0.1", port=5000, log_level="info")
