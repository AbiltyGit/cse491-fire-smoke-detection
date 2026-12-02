from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")
    database_url: str = "postgresql://pyroguard:changeme@db:5432/pyroguard_db"
    yolo_weights_path: str = "/app/weights/best.pt"
    conf_threshold: float = 0.45
    temporal_window_size: int = 4
    alert_cooldown_seconds: float = 30.0
    snapshots_dir: str = "/app/snapshots"
    public_base_url: str = "http://localhost:8000"
    fcm_credentials_path: str = "/app/secrets/firebase-adminsdk.json"


settings = Settings()
