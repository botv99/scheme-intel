"""
Telegram Admin Notifier for Watchlist Candidate Approvals.
Dispatches formatted benchmark cards with interactive [YES / NO] inline keyboard.
"""
from __future__ import annotations

import os
from typing import List, Optional
from .models import WatchlistProposal
from ..notifier import send_telegram
from ..schemes.registry import SchemeRegistry
from ..logger import get_logger

logger = get_logger(__name__)


def render_proposal_admin_card(proposal: WatchlistProposal) -> str:
    """Format Telegram message for admin review with benchmark breakdown."""
    scfg = SchemeRegistry.get(proposal.scheme_id)
    scheme_name = scfg.name if scfg else proposal.scheme_id.upper()
    bd = proposal.score_breakdown

    val_str = f"₹{proposal.contract_value_cr:,.1f} Cr" if proposal.contract_value_cr else "Tender Award"

    lines = [
        "🔔 *SCHEME INTEL — WATCHLIST CANDIDATE DISCOVERY*",
        "",
        f"🏛️ *Scheme:* {scheme_name}",
        f"🏢 *Stock:* *{proposal.name}* (`{proposal.symbol}`)",
        "",
        f"🎯 *Benchmark Score:* *{proposal.benchmark_score:.1f}/100* [PASSED]",
        f"• *Scheme Relevance:* {bd.scheme_relevance:.1f}/25",
        f"• *News Coverage:* {bd.news_coverage:.1f}/20",
        f"• *Contract / Bulk Order:* {bd.contract_value:.1f}/25 ({val_str})",
        f"• *Growth Potential:* {bd.growth_potential:.1f}/15",
        f"• *AI Deterministic:* {bd.ai_deterministic:.1f}/15",
        "",
    ]

    if proposal.contract_details:
        lines.extend([
            f"📄 *Key Contract / Order:*",
            f"_{proposal.contract_details.title}_",
            "",
        ])

    lines.extend([
        f"💡 *Growth & Policy Thesis:*",
        f"{proposal.public_rationale or proposal.growth_thesis}",
        "",
        f"❓ *Do you authorize adding `{proposal.symbol}` to the {scheme_name} watchlist?*",
    ])

    return "\n".join(lines)


def get_proposal_inline_keyboard(proposal_id: str) -> dict:
    """Construct inline keyboard with two admin options: YES and NO."""
    return {
        "inline_keyboard": [
            [
                {"text": "✅ Add to Watchlist (YES)", "callback_data": f"proposal:approve:{proposal_id}"},
                {"text": "❌ Reject (NO)", "callback_data": f"proposal:reject:{proposal_id}"},
            ]
        ]
    }


class DiscoveryAdminNotifier:
    """Handles dispatching candidate approval requests to the system administrator."""

    def __init__(self, admin_chat_id: Optional[str] = None):
        self.admin_chat_id = admin_chat_id or os.getenv("TELEGRAM_ADMIN_CHAT_ID") or os.getenv("TELEGRAM_CHAT_ID")

    def notify_admin_proposal(
        self,
        proposal: WatchlistProposal,
        chat_id: Optional[str] = None,
    ) -> bool:
        """Send proposal review card with inline keyboard to administrator."""
        target_chat = chat_id or self.admin_chat_id
        if not target_chat:
            logger.warning("[DISCOVERY NOTIFIER] No admin chat ID configured - skipping Telegram proposal send.")
            return False

        message = render_proposal_admin_card(proposal)
        reply_markup = get_proposal_inline_keyboard(proposal.proposal_id)

        try:
            success = send_telegram(
                message=message,
                chat_ids=[target_chat],
                parse_mode="Markdown",
                reply_markup=reply_markup,
                request_id=f"DISC-{proposal.proposal_id}",
            )
            logger.info(
                "[DISCOVERY NOTIFIER] Sent proposal %s to admin chat %s: success=%s",
                proposal.proposal_id,
                target_chat,
                success,
            )
            return success
        except Exception as e:
            logger.error("[DISCOVERY NOTIFIER] Failed sending proposal notification: %s", e)
            return False
