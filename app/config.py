import os


class Settings:
    database_url = os.getenv(
        "DATABASE_URL",
        "postgresql+psycopg://complyr:change-this-local-password@localhost:5432/complyr",
    )
    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    document_storage_dir = os.getenv("DOCUMENT_STORAGE_DIR", "/data/regulatory-documents")
    user_agent = os.getenv("CRAWL_USER_AGENT", "ComplyrIngestionBot/0.1 (contact: ops@example.com)")
    max_documents_per_run = int(os.getenv("MAX_DOCUMENTS_PER_RUN", "100"))
    ocr_enabled = os.getenv("OCR_ENABLED", "true").lower() == "true"
    nvidia_api_key = os.getenv("NVIDIA_API_KEY", "")
    nvidia_base_url = os.getenv("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1")
    nemotron_model = os.getenv("NEMOTRON_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b")
    verifier_api_key = os.getenv("VERIFIER_API_KEY", "") or os.getenv("NVIDIA_API_KEY", "")
    verifier_base_url = os.getenv("VERIFIER_BASE_URL", "") or os.getenv(
        "NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1"
    )
    verifier_model = os.getenv("VERIFIER_MODEL", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning")
    applicability_service_url = os.getenv("APPLICABILITY_SERVICE_URL", "http://applicability:8001")
    auto_pipeline_enabled = os.getenv("AUTO_PIPELINE_ENABLED", "true").lower() == "true"


settings = Settings()

RBI_SOURCES = [
    ("rbi_notifications_rss", "https://rbi.org.in/notifications_rss.xml", "rss"),
    ("rbi_notifications", "https://rbi.org.in/scripts/NotificationUser.aspx", "listing"),
    ("rbi_master_directions", "https://rbi.org.in/Scripts/BS_ViewMasDirections.aspx", "listing"),
    ("rbi_nbfc_notifications", "https://rbi.org.in/scripts/BS_ViewNBFCNotification.aspx", "listing"),
]
