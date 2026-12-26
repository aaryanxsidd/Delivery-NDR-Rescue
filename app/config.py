
import os
from dotenv import load_dotenv

# Load environment variables from the .env file
load_dotenv()


class Settings:
    TMS_BASE_URL = os.getenv(
        "TMS_BASE_URL",
        "https://d2fx6o52qv8n2b.cloudfront.net"
    )

    TMS_API_KEY = os.getenv("TMS_API_KEY", "")


settings = Settings()
