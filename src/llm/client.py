from google import genai

from src.config import settings

# Both calls use the same model — free tier, vision-capable, supports JSON schema.
# Keep two constants in case we want to split later (e.g. lite for the text-only call).
VISION_MODEL = "gemini-2.5-flash"
TEXT_MODEL = "gemini-2.5-flash"

client = genai.Client(api_key=settings.GEMINI_API_KEY)
