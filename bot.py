import os
import asyncio
import logging
import discord
from discord.ext import commands
from openai import OpenAI

# -------------------- CONFIG (ENV) --------------------
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
DEESEEK_API_KEY = os.getenv("DEESEEK_API_KEY")         # required
TARGET_CHANNEL_ID = os.getenv("TARGET_CHANNEL_ID", "") # optional, channel ID only
BOT_PREFIX = os.getenv("BOT_PREFIX", "!")
MAX_TOKENS = int(os.getenv("MAX_TOKENS", "150"))
# number of retries for transient errors
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "1"))
RETRY_BASE_SECONDS = float(os.getenv("RETRY_BASE_SECONDS", "1.5"))

# -------------------- LOGGING --------------------
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("banglishbot")

# -------------------- PRECHECK --------------------
if not DISCORD_TOKEN:
    logger.error("DISCORD_TOKEN is not set. Exiting.")
    raise SystemExit("Missing DISCORD_TOKEN")
if not DEESEEK_API_KEY:
    logger.error("DEESEEK_API_KEY is not set. Exiting.")
    raise SystemExit("Missing DEESEEK_API_KEY")

# -------------------- DISCORD SETUP --------------------
intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix=BOT_PREFIX, intents=intents)

# -------------------- DEEPSEEK / OpenAI CLIENT --------------------
# Uses the OpenAI-compatible client; pass api_key only
client = OpenAI(api_key=DEESEEK_API_KEY)

SYSTEM_PROMPT = (
    "You are a funny, chill Bangladeshi Discord bot. "
    "Reply in Banglish (mix of Bangla + English) with humour and small emojis. "
    "Be casual and friendly, but also logical and accurate when asked serious questions."
)

def should_respond(message: discord.Message) -> bool:
    if message.author.bot:
        return False
    if TARGET_CHANNEL_ID:
        return str(message.channel.id) == str(TARGET_CHANNEL_ID)
    # respond to mentions or prefix
    if bot.user and bot.user.mentioned_in(message):
        return True
    if message.content.strip().startswith(BOT_PREFIX):
        return True
    return False

async def call_model_with_retries(messages_payload):
    """Call the model with a simple retry loop for transient failures."""
    last_exc = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            resp = client.chat.completions.create(
                model="deepseek-r1",
                messages=messages_payload,
                max_tokens=MAX_TOKENS
            )
            return resp
        except Exception as e:
            last_exc = e
            # If quota or rate limit, bail early (no retry)
            err_text = str(e).lower()
            if "insufficient_quota" in err_text or "quota" in err_text or "429" in err_text:
                raise
            # else transient -> wait and retry
            if attempt < MAX_RETRIES:
                wait = RETRY_BASE_SECONDS * (2 ** attempt)
                logger.warning(f"Transient error calling model (attempt {attempt+1}), retrying in {wait:.1f}s: {e}")
                await asyncio.sleep(wait)
            else:
                logger.exception("Model call failed after retries")
                raise last_exc

@bot.event
async def on_ready():
    logger.info(f"✅ Logged in as {bot.user} (id={bot.user.id})")

@bot.event
async def on_message(message: discord.Message):
    if not should_respond(message):
        return

    # normalize user text (remove prefix if used)
    text = message.content.strip()
    if text.startswith(BOT_PREFIX):
        text = text[len(BOT_PREFIX):].strip()
    # if mention-only, provide a short greeting trigger
    if text == "" and message.mentions:
        text = "Salaam bro! Ki khobor? (greet please)"

    # build messages for chat API
    messages_payload = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": text}
    ]

    try:
        # call model (with retries)
        response = await call_model_with_retries(messages_payload)

        # extract reply safely (support object-like or dict-like)
        reply = None
        try:
            # expected object-like response
            reply = response.choices[0].message.content
        except Exception:
            # fallback to dict access
            try:
                data = dict(response)
            except Exception:
                data = response
            try:
                reply = data["choices"][0].get("message", {}).get("content", "") \
                        or data["choices"][0].get("text", "")
            except Exception:
                reply = None

        if not reply:
            reply = "Areh bhai, kichu bujhina — abar bolo 😅"

        # trim too-long messages
        if len(reply) > 1900:
            reply = reply[:1900] + "\n\n... (reply trimmed)"

        await message.channel.send(reply)

    except Exception as e:
        err_str = str(e)
        lower = err_str.lower()
        # quota / rate-limit friendly message
        if "insufficient_quota" in lower or "quota" in lower or "429" in lower or "rate limit" in lower:
            friendly = (
                "Areh bhai, OpenAI/DeepSeek quota khatam hoye geche 😅\n"
                "Either the API key ran out of free credits or rate-limited. Try again later or add a paid key."
            )
            try:
                await message.channel.send(friendly)
            except Exception:
                logger.error("Failed to send quota message to Discord")
            logger.warning("Quota/rate-limit error from model: %s", err_str)
            return

        # generic friendly error
        short = err_str[:300]
        try:
            await message.channel.send(f"Areh bhai, kichu problem hoise 😅\nError: {short}")
        except Exception:
            logger.error("Could not send error message to Discord")
        logger.exception("Unhandled error in on_message:")

# -------------------- RUN --------------------
if __name__ == "__main__":
    bot.run(DISCORD_TOKEN)
