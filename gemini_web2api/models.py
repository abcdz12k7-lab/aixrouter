"""Model definitions and mapping from Gemini frontend JS source."""

# MODE_CATEGORY enum from 028-6eb337387583.js:
#   1=FAST, 2=THINKING, 3=PRO, 4=AUTO, 5=FAST_DYNAMIC_THINKING, 6=FLASH_LITE
#
# Metadata flags (used for documentation honesty, see API_DOCUMENTATION.md):
#   alias_of        -- this id is an alias of another model id
#   requires_cookie -- real backend routing needs a Gemini Advanced cookie;
#                      without one the upstream serves Flash instead. The
#                      gateway never claims otherwise.

MODELS = {
    "gemini-3.7-flash": {
        "mode": 1, "think": 4,
        "desc": "Latest all-around model (Gemini 3.7 Flash)",
    },
    "gemini-3.6-flash": {
        "mode": 1, "think": 4,
        "desc": "All-around model (Gemini 3.6 Flash)",
    },
    "gemini-3.5-flash": {
        "mode": 1, "think": 4, "alias_of": "gemini-3.6-flash",
        "desc": "Alias for gemini-3.6-flash (backend upgraded)",
    },
    "gemini-3.5-flash-thinking": {
        "mode": 2, "think": 0,
        "desc": "Deep thinking mode, longest output (~20k chars)",
    },
    "gemini-3.1-pro": {
        "mode": 3, "think": 4, "requires_cookie": True,
        "desc": "Pro model (requires cookie for real routing)",
    },
    "gemini-3.1-pro-enhanced": {
        "mode": 3, "think": 4, "extra": {31: 2, 80: 3}, "requires_cookie": True,
        "desc": "Pro with enhanced output (experimental)",
    },
    "gemini-auto": {
        "mode": 4, "think": 4,
        "desc": "Auto model selection",
    },
    "gemini-3.5-flash-thinking-lite": {
        "mode": 5, "think": 0,
        "desc": "Dynamic thinking with adaptive depth",
    },
    "gemini-flash-lite": {
        "mode": 6, "think": 4,
        "desc": "Lightweight fast model",
    },
}


def resolve_model(model_name: str, default: str = "gemini-3.6-flash"):
    """Resolve model name to (name, mode_id, think_mode, error, extra_fields).

    Unknown model identifiers are rejected with an error (the HTTP layer
    maps "Unknown model:" errors to 404). They are never silently served
    by a different model. Thinking depth suffixes @think=0..4 are
    validated.
    """
    if not isinstance(model_name, str) or not model_name.strip():
        return None, None, None, "Invalid model: model must be a non-empty string", None
    model_name = model_name.strip()
    think_override = None
    if "@think=" in model_name:
        model_name, think_str = model_name.rsplit("@think=", 1)
        try:
            think_override = int(think_str)
        except ValueError:
            return None, None, None, f"Invalid think level: {think_str} (expected integer 0-4)", None
        if not (0 <= think_override <= 4):
            return None, None, None, f"Invalid think level: {think_str} (expected integer 0-4)", None
    cfg = MODELS.get(model_name)
    if not cfg:
        return None, None, None, f"Unknown model: {model_name}", None
    mode_id = cfg["mode"]
    think_mode = think_override if think_override is not None else cfg["think"]
    extra = cfg.get("extra")
    return model_name, mode_id, think_mode, None, extra
