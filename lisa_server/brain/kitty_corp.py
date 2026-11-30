"""KITTY CORP · KITTY LABS unified company context & directory (Ref: KC-NOT-2026-003).

Keeps official product direction, leadership, planned roadmap targets, third-party
non-affiliation disclosures, and boundaries self-contained inside LISA.
"""
from __future__ import annotations

import json
import re
from typing import Any

CORP_ORIGIN = "https://kittycorp.vercel.app"
NOTICE_REF = "KC-NOT-2026-003"
NOTICE_DATE = "2026-11-29"

CORP_PRODUCTS: tuple[dict[str, str], ...] = (
    {
        "id": "lisa",
        "name": "LISA — A Multilingual AI Companion",
        "href": f"{CORP_ORIGIN}/lisa-ai",
        "status": "Active Development (Pre-Release · V1.0.1 Unified Foundation)",
        "summary": (
            "KITTY CORP's unified personal AI companion consolidating the former KITTY AI "
            "backend architecture and prior character research into one cross-platform product "
            "(Windows desktop and Android, starting in India with planned international expansion)."
        ),
    },
    {
        "id": "kitty-ai",
        "name": "KITTY AI (Consolidated into LISA)",
        "href": f"{CORP_ORIGIN}/kitty-ai",
        "status": "Retired Standalone · Backend Unified into LISA",
        "summary": "Previous KITTY AI backend architecture and multi-provider routing merged directly into LISA.",
    },
    {
        "id": "secretchat",
        "name": "SecretChat",
        "href": f"{CORP_ORIGIN}/secretchat",
        "summary": "Separate private-room messaging product. LISA cannot read, decrypt, or send its messages.",
    },
    {
        "id": "sentinel",
        "name": "KITTY Sentinel",
        "href": f"{CORP_ORIGIN}/sentinel",
        "summary": "Experimental robotics and computer-vision prototype under KITTY CORP research.",
    },
)

CORP_FACTS: dict[str, Any] = {
    "schemaVersion": 3,
    "noticeRef": NOTICE_REF,
    "noticeDate": NOTICE_DATE,
    "organization": "KITTY CORP · KITTY LABS",
    "company": (
        "KITTY CORP · KITTY LABS develops LISA, consolidating prior KITTY AI backend architecture "
        "and character research into one unified multilingual AI companion."
    ),
    "leadership": [
        {"name": "Virat Anand", "role": "Founder & CEO, KITTY CORP"},
        {"name": "Aman", "role": "Co-Founder & CTO, KITTY CORP"},
    ],
    "targetMarket": "India (Primary), International (Future)",
    "commercialModel": "Planned freemium model (free access + optional paid plans), starting in India",
    "plannedLanguages": ["Hindi", "English", "Hinglish", "Bengali", "Marathi", "Tamil", "Telugu"],
    "website": CORP_ORIGIN,
    "contact": f"{CORP_ORIGIN}/contact",
    "feedback": f"{CORP_ORIGIN}/contact?subject=Review",
    "productsPage": f"{CORP_ORIGIN}/products",
    "supportEmail": "support@thekittycorp.com",
    "founderLinkedIn": "https://www.linkedin.com/in/virat-anand-928460442/",
    "products": list(CORP_PRODUCTS),
    "disclosures": [
        "LISA is under active development; features, availability, specs, and pricing may change without guarantee.",
        "Research and implementation are independent, informed by publicly available companion concepts (e.g., Amica), with no implied ownership or affiliation with any third-party project.",
        "Planned regional languages, voice features, and productivity modules are development targets until shipped.",
        "Third-party technologies remain subject to their respective licences and terms; no statutory IP registrations or guarantees are claimed.",
    ],
}

CORP_BOUNDARY = (
    "Represent KITTY CORP · KITTY LABS accurately using official notice KC-NOT-2026-003 facts: "
    "clearly separate shipped capabilities from planned roadmap targets (regional Indian languages, closed beta, "
    "future paid plans, computer interaction, authorized smart-home integrations), state independence with zero "
    "implied ownership/affiliation with external companion projects, and never access private SecretChat data."
)

_CORP_RE = re.compile(
    r"kitty|lisa|secret[\s-]?chat|sentinel|virat|aman\b|kc-not|thekittycorp|corp\b|your company|your products|your creator|your founder",
    re.IGNORECASE,
)


def is_corp_question(text: str) -> bool:
    return bool(_CORP_RE.search(text or ""))


def corp_prompt() -> str:
    return (
        f"KITTY CORP unified context ({NOTICE_REF}): {CORP_BOUNDARY}\n"
        f"Official public directory: {json.dumps(CORP_FACTS, ensure_ascii=False)}"
    )
