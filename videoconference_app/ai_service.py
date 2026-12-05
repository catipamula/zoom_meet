import base64
import json
import math
import os
import re
from typing import Any, Dict, List, Optional

from decouple import Config, RepositoryEnv
from django.conf import settings
from google import genai
from google.genai import types

GEMINI_TEXT_MODEL = "gemini-3.8-flash"
GEMINI_EMBED_MODEL = "gemini-embedding-001"
INLINE_MAX_BYTES = 10 * 1024 * 1024  # 10 MB threshold for inline vs Files API


def get_gemini_api_key() -> str:
    env_path = os.path.join(settings.BASE_DIR, ".env")
    if os.path.exists(env_path):
        try:
            fresh_key = Config(RepositoryEnv(env_path))("GEMINI_API_KEY", default="").strip()
            if fresh_key:
                return fresh_key
        except Exception:
            pass
    return (os.environ.get("GEMINI_API_KEY", "") or getattr(settings, "GEMINI_API_KEY", "")).strip()


def _format_gemini_error(exc: Exception, action_label: str) -> str:
    msg = str(exc)
    lower = msg.lower()
    if "leaked" in lower:
        return (
            "Your GEMINI_API_KEY was disabled by Google because it was reported as leaked. "
            "Create a new API key in Google AI Studio, paste it into .env (now ignored by git), and try again."
        )
    if "api_key_invalid" in lower or "invalid api key" in lower or "401" in lower:
        return "Invalid GEMINI_API_KEY. Check the key in your .env file."
    if "429" in lower or "resource_exhausted" in lower or "quota" in lower:
        return "Gemini Free Tier rate limit reached (HTTP 429). Please wait a moment and try again."
    return f"{action_label} failed: {msg}"


def is_ai_configured() -> bool:
    return bool(get_gemini_api_key())


def get_genai_client() -> Optional[genai.Client]:
    api_key = get_gemini_api_key()
    if not api_key:
        return None
    return genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=20000))


def cosine_similarity(vec_a: List[float], vec_b: List[float]) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def compute_embedding(text: str) -> List[float]:
    """Generate a compact 256-dim embedding using gemini-embedding-001."""
    clean_text = (text or "").strip()
    if not clean_text:
        return []
    client = get_genai_client()
    if client is None:
        return []
    try:
        resp = client.models.embed_content(
            model=GEMINI_EMBED_MODEL,
            contents=clean_text[:8000],
            config=types.EmbedContentConfig(output_dimensionality=256),
        )
        if resp.embeddings:
            return list(resp.embeddings[0].values)
    except Exception:
        return []
    return []


def _parse_json_output(raw_text: Optional[str], fallback: Dict[str, Any]) -> Dict[str, Any]:
    if not raw_text:
        return fallback
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw_text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass
    return fallback


def analyze_meeting_media(
    *,
    file_path: Optional[str] = None,
    mime_type: Optional[str] = None,
    transcript_text: str = "",
    title: str = "",
) -> Dict[str, Any]:
    """Summarize a meeting recording (audio/video) or transcript into structured insights."""
    client = get_genai_client()
    if client is None:
        return {
            "ok": False,
            "ai_configured": False,
            "error": "GEMINI_API_KEY is not configured in .env yet.",
        }

    schema = {
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "Short descriptive meeting title."},
            "summary": {"type": "string", "description": "Concise executive summary (3-5 sentences)."},
            "transcript": {"type": "string", "description": "Clean speaker-labeled transcript with timestamps if available."},
            "action_items": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Concrete follow-up action items with owners when mentioned.",
            },
            "decisions": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Key decisions agreed upon during the meeting.",
            },
            "chapters": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "timestamp": {"type": "string"},
                        "topic": {"type": "string"},
                    },
                    "required": ["timestamp", "topic"],
                },
                "description": "Topic timeline chapters.",
            },
        },
        "required": ["title", "summary", "transcript", "action_items", "decisions", "chapters"],
    }

    prompt = (
        "Analyze this meeting recording or transcript. Return a clear executive summary, "
        "clean transcript, concrete action items, key decisions, and topic chapters."
    )
    if title:
        prompt += f" Suggested title context: {title}."

    uploaded_file = None
    try:
        content_parts: List[Dict[str, Any]] = [{"type": "text", "text": prompt}]
        if transcript_text.strip():
            content_parts.append({"type": "text", "text": f"Meeting transcript / notes:\n{transcript_text.strip()}"})

        if file_path and os.path.exists(file_path):
            file_size = os.path.getsize(file_path)
            resolved_mime = mime_type or ("video/webm" if file_path.endswith(".webm") else "audio/webm")
            media_kind = "video" if resolved_mime.startswith("video/") else "audio"

            if file_size > INLINE_MAX_BYTES:
                uploaded_file = client.files.upload(file=file_path)
                content_parts.append({
                    "type": media_kind,
                    "uri": uploaded_file.uri,
                    "mime_type": uploaded_file.mime_type or resolved_mime,
                })
            else:
                with open(file_path, "rb") as f:
                    b64_data = base64.b64encode(f.read()).decode("utf-8")
                content_parts.append({
                    "type": media_kind,
                    "data": b64_data,
                    "mime_type": resolved_mime,
                })

        interaction = client.interactions.create(
            model=GEMINI_TEXT_MODEL,
            input=content_parts,
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": schema,
            },
            store=False,
        )
        parsed = _parse_json_output(interaction.output_text, {})
        if not parsed:
            return {"ok": False, "ai_configured": True, "error": "Gemini returned an empty response."}

        combined_for_embed = "\n".join([
            parsed.get("title", ""),
            parsed.get("summary", ""),
            " ".join(parsed.get("decisions", [])),
            " ".join(parsed.get("action_items", [])),
            parsed.get("transcript", "")[:3000],
        ])
        embedding = compute_embedding(combined_for_embed)

        return {
            "ok": True,
            "ai_configured": True,
            "title": parsed.get("title") or title or "Meeting Summary",
            "summary": parsed.get("summary", ""),
            "transcript": parsed.get("transcript") or transcript_text,
            "action_items": parsed.get("action_items", []),
            "decisions": parsed.get("decisions", []),
            "chapters": parsed.get("chapters", []),
            "embedding": embedding,
        }
    except Exception as exc:
        return {"ok": False, "ai_configured": True, "error": _format_gemini_error(exc, "Gemini analysis")}
    finally:
        if uploaded_file is not None:
            try:
                client.files.delete(name=uploaded_file.name)
            except Exception:
                pass


def ask_meetings_rag(question: str, insights: List[Any]) -> Dict[str, Any]:
    """Search stored MeetingInsight rows via embeddings + keyword overlap and answer via Gemini."""
    client = get_genai_client()
    if client is None:
        return {
            "ok": False,
            "ai_configured": False,
            "error": "GEMINI_API_KEY is not configured in .env yet.",
        }
    if not insights:
        return {
            "ok": True,
            "ai_configured": True,
            "answer": "You do not have any analyzed meetings yet. Record a call or paste meeting notes first.",
            "sources": [],
        }

    q_embed = compute_embedding(question)
    q_words = set(re.findall(r"\w+", question.lower()))

    scored = []
    for item in insights:
        sim = cosine_similarity(q_embed, item.embedding or []) if q_embed else 0.0
        haystack = f"{item.title} {item.summary} {item.transcript}".lower()
        kw_hits = sum(1 for w in q_words if len(w) > 2 and w in haystack)
        score = sim + (0.05 * kw_hits)
        scored.append((score, item))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    top_items = [item for _, item in scored[:4]]

    context_blocks = []
    sources = []
    for item in top_items:
        sources.append({"id": item.id, "title": item.title, "room_id": item.room_id})
        context_blocks.append(
            f"[Meeting: {item.title} | Room: {item.room_id or 'N/A'} | Date: {item.created_at:%Y-%m-%d}]\n"
            f"Summary: {item.summary}\n"
            f"Decisions: {', '.join(item.decisions or [])}\n"
            f"Action Items: {', '.join(item.action_items or [])}\n"
            f"Transcript Excerpt: {(item.transcript or '')[:1500]}"
        )

    prompt = (
        "Answer the user's question using ONLY the meeting records provided below. "
        "Cite the meeting title(s) when referencing decisions or action items. "
        "If the answer is not in the records, say so clearly.\n\n"
        f"Question: {question}\n\n"
        + "\n\n---\n\n".join(context_blocks)
    )

    try:
        interaction = client.interactions.create(
            model=GEMINI_TEXT_MODEL,
            input=prompt,
            store=False,
        )
        return {
            "ok": True,
            "ai_configured": True,
            "answer": interaction.output_text or "No answer generated.",
            "sources": sources,
        }
    except Exception as exc:
        return {"ok": False, "ai_configured": True, "error": _format_gemini_error(exc, "RAG query")}


def meeting_copilot_reply(
    *,
    prompt: str,
    room_id: str = "",
    transcript_context: str = "",
    image_base64: Optional[str] = None,
    image_mime: str = "image/jpeg",
) -> Dict[str, Any]:
    """In-meeting @AI Copilot supporting live transcript context and optional screen-share frames."""
    client = get_genai_client()
    if client is None:
        return {
            "ok": False,
            "ai_configured": False,
            "error": "GEMINI_API_KEY is not configured in .env yet.",
        }

    system_context = (
        f"You are Zoom AI Copilot inside live meeting room '{room_id or 'Active Room'}'. "
        "Be concise, practical, and structured with bullet points when helpful."
    )
    if transcript_context.strip():
        system_context += f"\n\nRecent meeting transcript/captions:\n{transcript_context.strip()[-4000:]}"

    content_parts: List[Dict[str, Any]] = [
        {"type": "text", "text": f"{system_context}\n\nUser request: {prompt.strip()}"}
    ]

    if image_base64:
        clean_b64 = image_base64.split(",", 1)[-1]
        content_parts.append({
            "type": "image",
            "data": clean_b64,
            "mime_type": image_mime,
        })

    try:
        interaction = client.interactions.create(
            model=GEMINI_TEXT_MODEL,
            input=content_parts,
            store=False,
        )
        return {
            "ok": True,
            "ai_configured": True,
            "reply": interaction.output_text or "",
        }
    except Exception as exc:
        return {"ok": False, "ai_configured": True, "error": _format_gemini_error(exc, "Copilot")}


def transcribe_and_translate(
    *,
    text: str = "",
    audio_base64: Optional[str] = None,
    audio_mime: str = "audio/webm",
    target_language: str = "English",
) -> Dict[str, Any]:
    """Transcribe optional audio or translate spoken caption text into target_language."""
    client = get_genai_client()
    if client is None:
        return {
            "ok": False,
            "ai_configured": False,
            "original_text": text,
            "translated_text": text,
            "error": "GEMINI_API_KEY is not configured in .env yet.",
        }

    schema = {
        "type": "object",
        "properties": {
            "original_text": {"type": "string"},
            "detected_language": {"type": "string"},
            "translated_text": {"type": "string"},
        },
        "required": ["original_text", "detected_language", "translated_text"],
    }

    prompt = (
        f"Transcribe the speech (if audio is given) or read the provided caption text, "
        f"detect its language, and translate it naturally into {target_language}. "
        f"If it is already in {target_language}, keep translated_text identical or cleanly punctuated."
    )

    content_parts: List[Dict[str, Any]] = [{"type": "text", "text": prompt}]
    if text.strip():
        content_parts.append({"type": "text", "text": f"Caption text: {text.strip()}"})
    if audio_base64:
        clean_b64 = audio_base64.split(",", 1)[-1]
        content_parts.append({
            "type": "audio",
            "data": clean_b64,
            "mime_type": audio_mime,
        })

    try:
        interaction = client.interactions.create(
            model=GEMINI_TEXT_MODEL,
            input=content_parts,
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": schema,
            },
            store=False,
        )
        parsed = _parse_json_output(interaction.output_text, {})
        return {
            "ok": True,
            "ai_configured": True,
            "original_text": parsed.get("original_text") or text,
            "detected_language": parsed.get("detected_language", "Unknown"),
            "translated_text": parsed.get("translated_text") or text,
        }
    except Exception as exc:
        return {
            "ok": False,
            "ai_configured": True,
            "original_text": text,
            "translated_text": text,
            "error": _format_gemini_error(exc, "Translation"),
        }


def smart_match_room(user_topics: str, active_rooms: Dict[str, Dict[str, Any]]) -> Optional[str]:
    """Choose the best waiting room (<2 participants) using embedding similarity + keyword overlap."""
    candidates = [
        (room_id, meta)
        for room_id, meta in active_rooms.items()
        if isinstance(meta, dict) and meta.get("count", 0) < 2
    ]
    if not candidates:
        return None
    clean_topics = (user_topics or "").strip()
    if not clean_topics:
        return candidates[0][0]

    user_embed = compute_embedding(clean_topics)
    user_words = set(re.findall(r"\w+", clean_topics.lower()))

    best_room = candidates[0][0]
    best_score = -1.0
    for room_id, meta in candidates:
        room_topics = meta.get("topics", "")
        room_embed = meta.get("embedding", [])
        sim = cosine_similarity(user_embed, room_embed) if (user_embed and room_embed) else 0.0
        room_words = set(re.findall(r"\w+", room_topics.lower()))
        overlap = len(user_words & room_words) * 0.1
        score = sim + overlap
        if score > best_score:
            best_score = score
            best_room = room_id
    return best_room


def generate_icebreakers(topics: str = "") -> List[str]:
    """Generate 3 conversation starters tailored to random call topics."""
    fallback = [
        "What project or skill are you most excited to work on this week?",
        "What's one tool or workflow trick that recently saved you time?",
        "If we had 10 minutes to brainstorm a mini-app together, what would we build?",
    ]
    client = get_genai_client()
    if client is None:
        return fallback

    schema = {
        "type": "object",
        "properties": {
            "icebreakers": {
                "type": "array",
                "items": {"type": "string"},
            }
        },
        "required": ["icebreakers"],
    }
    topic_note = f"Interests/topics: {topics.strip()}" if topics.strip() else "General friendly networking / tech collaboration."
    try:
        interaction = client.interactions.create(
            model=GEMINI_TEXT_MODEL,
            input=f"Generate 3 concise, friendly 1-sentence video-call icebreaker questions. {topic_note}",
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": schema,
            },
            store=False,
        )
        parsed = _parse_json_output(interaction.output_text, {})
        items = parsed.get("icebreakers")
        if isinstance(items, list) and items:
            return [str(x) for x in items[:3]]
    except Exception:
        pass
    return fallback


def moderate_message(text: str) -> Dict[str, Any]:
    """Check chat/caption text for harassment, hate speech, or unsafe content."""
    clean = (text or "").strip()
    if not clean:
        return {"flagged": False, "reason": ""}

    client = get_genai_client()
    if client is None:
        return {"flagged": False, "reason": "", "ai_configured": False}

    schema = {
        "type": "object",
        "properties": {
            "flagged": {"type": "boolean"},
            "reason": {"type": "string"},
        },
        "required": ["flagged", "reason"],
    }
    try:
        interaction = client.interactions.create(
            model=GEMINI_TEXT_MODEL,
            input=(
                "Classify whether the following live video call message contains severe toxicity, "
                "harassment, hate speech, or threats. Normal disagreements or technical terms are safe.\n\n"
                f"Message: {clean}"
            ),
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": schema,
            },
            store=False,
        )
        parsed = _parse_json_output(interaction.output_text, {})
        return {
            "flagged": bool(parsed.get("flagged", False)),
            "reason": parsed.get("reason", ""),
            "ai_configured": True,
        }
    except Exception:
        return {"flagged": False, "reason": "", "ai_configured": True}


def triage_support_message(name: str, email: str, message: str) -> Dict[str, Any]:
    """Classify a support message and provide instant self-help guidance."""
    client = get_genai_client()
    if client is None:
        return {
            "ok": False,
            "ai_configured": False,
            "error": "GEMINI_API_KEY is not configured in .env yet.",
        }

    schema = {
        "type": "object",
        "properties": {
            "category": {"type": "string", "description": "Bug, Audio/Video Issue, Account/Auth, Feature Request, or General."},
            "urgency": {"type": "string", "description": "Low, Medium, or High."},
            "suggested_steps": {
                "type": "array",
                "items": {"type": "string"},
                "description": "2-4 actionable troubleshooting steps the user can try immediately.",
            },
            "summary": {"type": "string", "description": "One-sentence triage summary for the support team."},
        },
        "required": ["category", "urgency", "suggested_steps", "summary"],
    }

    prompt = (
        f"You are the support triage assistant for the Zoom video conferencing web app.\n"
        f"User: {name or 'Guest'} ({email or 'no-email'})\n"
        f"Message: {message}"
    )

    try:
        interaction = client.interactions.create(
            model=GEMINI_TEXT_MODEL,
            input=prompt,
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": schema,
            },
            store=False,
        )
        parsed = _parse_json_output(interaction.output_text, {})
        return {
            "ok": True,
            "ai_configured": True,
            "category": parsed.get("category", "General"),
            "urgency": parsed.get("urgency", "Medium"),
            "suggested_steps": parsed.get("suggested_steps", []),
            "summary": parsed.get("summary", ""),
        }
    except Exception as exc:
        return {"ok": False, "ai_configured": True, "error": _format_gemini_error(exc, "Support triage")}


def parse_meeting_schedule(prompt_text: str) -> Dict[str, Any]:
    """Parse natural-language scheduling intent into structured meeting fields."""
    client = get_genai_client()
    if client is None:
        return {
            "ok": False,
            "ai_configured": False,
            "error": "GEMINI_API_KEY is not configured in .env yet.",
        }

    schema = {
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "Meeting title."},
            "scheduled_for": {"type": "string", "description": "Human-readable date and time."},
            "invitees": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Extracted invitee names or emails.",
            },
            "notes": {"type": "string", "description": "Suggested agenda or meeting description."},
        },
        "required": ["title", "scheduled_for", "invitees", "notes"],
    }

    try:
        interaction = client.interactions.create(
            model=GEMINI_TEXT_MODEL,
            input=(
                "Extract meeting scheduling details from this request. Provide a clean title, "
                "date/time string, list of invitees (names or emails), and a short 1-sentence agenda.\n\n"
                f"Request: {prompt_text}"
            ),
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": schema,
            },
            store=False,
        )
        parsed = _parse_json_output(interaction.output_text, {})
        return {
            "ok": True,
            "ai_configured": True,
            "title": parsed.get("title") or "Team Meeting",
            "scheduled_for": parsed.get("scheduled_for") or "Upcoming",
            "invitees": parsed.get("invitees") or [],
            "notes": parsed.get("notes") or "",
        }
    except Exception as exc:
        return {"ok": False, "ai_configured": True, "error": _format_gemini_error(exc, "Schedule parsing")}
