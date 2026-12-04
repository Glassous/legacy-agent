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

    # --- identity & authorization (GLPI plugin -> sidecar signed identity) ---
    identity_secret: str = "aisec_glpi_phase2_demo_identity_2026"
    identity_max_skew_seconds: int = 300
    internal_reset_token: str = "ireset_glpi_phase2_demo_token_2026"

    # --- audit & guardrails ---
    audit_log_path: str = "/app/data/audit.jsonl"
    audit_memory_limit: int = 500
    chat_max_input_chars: int = 2000
    chat_max_tool_iterations: int = 6
    chat_history_turns: int = 8
    chat_rate_limit_per_minute: int = 20
    action_ttl_seconds: int = 600

    # --- orchestration ---
    supervisor_enabled: bool = True
    sla_hours_by_priority: dict[int, int] = {1: 72, 2: 48, 3: 24, 4: 8, 5: 4}


settings = Settings()
