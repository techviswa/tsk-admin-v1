"""Settings read from the environment (backend/.env locally, the Render dashboard in production)."""

import logging
import os
import secrets
from dotenv import load_dotenv
from pathlib import Path
from production_config import validate_production_config


ROOT_DIR = Path(__file__).parent.parent  # backend/
load_dotenv(ROOT_DIR / '.env')

# ===== CONFIGURATION =====
PRODUCTION_CONFIG_STATUS = validate_production_config(os.environ, raise_on_error=False)
if not PRODUCTION_CONFIG_STATUS.get("ok", True):
    logging.getLogger("admincore.config").error(
        "Production configuration needs attention: %s",
        "; ".join(PRODUCTION_CONFIG_STATUS.get("errors", [])),
    )
for _config_warning in PRODUCTION_CONFIG_STATUS.get("warnings", []):
    logging.getLogger("admincore.config").warning("Production configuration advice: %s", _config_warning)
JWT_ALGORITHM = "HS256"
JWT_SECRET = os.environ.get("JWT_SECRET", secrets.token_hex(32))
POS_CORE_API_BASE_URL = os.environ.get("POS_CORE_API_BASE_URL", "").rstrip("/")
POS_CORE_API_KEY = os.environ.get("POS_CORE_API_KEY", "")
POS_CORE_OWNER_EMAIL = os.environ.get("POS_CORE_OWNER_EMAIL", "")
POS_CORE_OWNER_PASSWORD = os.environ.get("POS_CORE_OWNER_PASSWORD", "")
ADMINCORE_API_KEY = os.environ.get("ADMINCORE_API_KEY", "")
POS_CORE_REQUEST_TIMEOUT_SECONDS = int(os.environ.get("POS_CORE_REQUEST_TIMEOUT_SECONDS", "20"))
POS_BRIDGE_RESOURCE_TIMEOUT_SECONDS = int(os.environ.get("POS_BRIDGE_RESOURCE_TIMEOUT_SECONDS", "45"))
POS_CORE_RATE_LIMIT_COOLDOWN_SECONDS = int(os.environ.get("POS_CORE_RATE_LIMIT_COOLDOWN_SECONDS", "300"))
POS_PROVISIONING_MAX_ATTEMPTS = int(os.environ.get("POS_PROVISIONING_MAX_ATTEMPTS", "6"))
POS_PROVISIONING_WORKER_ENABLED = os.environ.get("POS_PROVISIONING_WORKER_ENABLED", "true").lower() != "false"
POS_PROVISIONING_WORKER_INTERVAL_SECONDS = int(os.environ.get("POS_PROVISIONING_WORKER_INTERVAL_SECONDS", "30"))
POS_PROVISIONING_INITIAL_DELAY_SECONDS = int(os.environ.get("POS_PROVISIONING_INITIAL_DELAY_SECONDS", "20"))
POS_PROVISIONING_RETRY_DELAYS_SECONDS = [30, 60, 180, 300, 600, 900]
POS_CORE_REQUEST_INTERVAL_SECONDS = max(0.0, float(os.environ.get("POS_CORE_REQUEST_INTERVAL_SECONDS", "1")))

# ===== LOGGING =====
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger("server")  # same name as before the split, so log searches keep working
