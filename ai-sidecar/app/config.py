from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    glpi_api_url: str = "http://glpi/apirest.php"
    glpi_app_token: str = "uops_glpi_phase2_demo_app_token_2026"
    glpi_user_token: str = "uops_glpi_phase2_demo_user_token_2026"
    webhook_secret: str = "whsec_glpi_phase2_demo_secret"

    llm_api_key: str = ""
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"

    checkpoint_db_path: str = "/app/data/checkpoints.db"
    triage_auto_apply_threshold: float = 0.80


settings = Settings()
