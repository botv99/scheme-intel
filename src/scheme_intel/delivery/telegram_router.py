"""
Telegram Message Router and Access Gatekeeper (Stage 3).
Routes incoming Telegram requests across three distinct paths:
1. FAST PATH: Instant (<100ms) answers from precalculated IntelligenceSnapshot. Zero GitHub Actions.
2. WORKFLOW PATH: Complex analytical/comparison queries dispatched to 04-telegram-query.yml.
3. RESEARCH PATH: Asynchronous deep policy research queued to SQLite ResearchQueue.
"""
from __future__ import annotations

import os
import time
from typing import Dict, List, Optional, Set
from datetime import datetime, timezone

from .github_dispatcher import GitHubWorkflowDispatcher
from .request_store import RequestStore, RequestStatus, ExecutionPath, TelegramRequest
from ..intelligence_memory.models import SnapshotHealthStatus
from ..intelligence_memory.resolver import IntentResolver, IntentType, ResolvedIntent
from ..intelligence_memory.retrieval import FastIntelligenceRetriever
from ..licensing.service import EntitlementService
from ..licensing.session import SessionStore
from ..schemes.registry import SchemeRegistry
from ..discovery.store import DynamicDiscoveryStore
from ..intelligence_memory.cards import (
    render_stock_card,
    render_why_card,
    render_what_card,
    render_when_card,
    render_scheme_card,
    render_setups_card,
    render_waiting_card,
    render_performance_card,
    render_benchmark_card,
    render_schemes_list_card,
    render_start_card,
    render_help_card,
    render_watchlist_card,
    render_stock_prompt_card,
    render_unknown_stock,
    render_unknown_scheme,
    render_snapshot_unavailable,
    render_snapshot_missing,
    render_snapshot_invalid,
    render_health_card,
    render_scheme_header_menu,
    get_scheme_inline_keyboard,
    render_schemes_select_menu,
    get_schemes_inline_keyboard,
    get_back_and_switch_inline_keyboard,
    render_intelligence_card,
    render_research_prompt_card,
)
from ..research.queue import ResearchQueue
from ..research.formatter import format_research_acknowledgement
from ..logger import get_logger

logger = get_logger(__name__)


class RouterResponse(str):
    """
    Subclass of str that optionally carries Telegram reply_markup (e.g. inline keyboard).
    Enables backward-compatible string assertions in existing callers/tests while
    supplying rich inline keyboard definitions to Telegram delivery handlers.
    """
    reply_markup: Optional[Dict[str, Any]] = None

    def __new__(cls, content: str, reply_markup: Optional[Dict[str, Any]] = None):
        obj = super().__new__(cls, content)
        obj.reply_markup = reply_markup
        return obj

    @property
    def text(self) -> str:
        return str(self)


class TelegramMessageRouter:
    """Routes incoming Telegram messages to fast memory cards, workflow dispatch, or async research."""

    def __init__(
        self,
        retriever: Optional[FastIntelligenceRetriever] = None,
        research_queue: Optional[ResearchQueue] = None,
        request_store: Optional[RequestStore] = None,
        dispatcher: Optional[GitHubWorkflowDispatcher] = None,
        allowed_user_ids: Optional[Set[str]] = None,
        allowed_chat_ids: Optional[Set[str]] = None,
        research_cooldown_seconds: int = 60,
        session_store: Optional[SessionStore] = None,
        entitlement_service: Optional[EntitlementService] = None,
    ):
        self.retriever = retriever or FastIntelligenceRetriever(auto_build_if_missing=False)
        self.research_queue = research_queue or ResearchQueue()
        self.request_store = request_store or RequestStore()
        self.dispatcher = dispatcher or GitHubWorkflowDispatcher()
        self.research_cooldown_seconds = research_cooldown_seconds
        self.session_store = session_store or SessionStore()
        self.entitlement_service = entitlement_service or EntitlementService()

        # User security filters
        self.allowed_user_ids = allowed_user_ids
        if self.allowed_user_ids is None:
            env_users = os.getenv("TELEGRAM_ALLOWED_USER_IDS", "")
            if env_users:
                self.allowed_user_ids = {u.strip() for u in env_users.split(",") if u.strip()}

        self.allowed_chat_ids = allowed_chat_ids
        if self.allowed_chat_ids is None:
            env_chats = os.getenv("TELEGRAM_ALLOWED_CHAT_IDS", "")
            if env_chats:
                self.allowed_chat_ids = {c.strip() for c in env_chats.split(",") if c.strip()}

        # Rate limiting state: user_id -> timestamp of last research request
        self._user_last_research: Dict[str, float] = {}

    def is_authorized(self, user_id: Optional[str] = None, chat_id: Optional[str] = None) -> bool:
        """Check if incoming user/chat is allowed to query the terminal."""
        if self.allowed_user_ids:
            if not user_id or str(user_id) not in self.allowed_user_ids:
                return False
        if self.allowed_chat_ids:
            if not chat_id or str(chat_id) not in self.allowed_chat_ids:
                return False
        return True

    def is_admin(self, user_id: Optional[str] = None, chat_id: Optional[str] = None) -> bool:
        """Check if incoming user/chat is an authorized administrator."""
        admin_uid = os.getenv("TELEGRAM_ADMIN_USER_ID", "").strip()
        admin_cid = os.getenv("TELEGRAM_ADMIN_CHAT_ID", "").strip()
        if admin_uid and user_id and str(user_id) == admin_uid:
            return True
        if admin_cid and chat_id and str(chat_id) == admin_cid:
            return True
        if not admin_uid and not admin_cid:
            if self.allowed_user_ids and user_id and str(user_id) in self.allowed_user_ids:
                return True
            if self.allowed_chat_ids and chat_id and str(chat_id) in self.allowed_chat_ids:
                return True
            if not self.allowed_user_ids and not self.allowed_chat_ids:
                return True
        return False

    def route_message(
        self,
        text: str,
        user_id: Optional[str] = None,
        chat_id: Optional[str] = None,
        request_id: Optional[str] = None,
        username: Optional[str] = None,
        update_id: Optional[int] = None,
    ) -> str:
        """
        Process incoming user text and return the immediate Telegram reply.
        Logs every request before processing.
        Branches across FAST, WORKFLOW, and RESEARCH execution paths.
        """
        raw_text = (text or "").strip()
        effective_req_id = request_id or self.request_store.generate_request_id()

        # 1. Authorization check
        if not self.is_authorized(user_id=user_id, chat_id=chat_id):
            logger.warning("[TELEGRAM] Blocked unauthorized query from user_id=%s, chat_id=%s", user_id, chat_id)
            self.request_store.log_request(
                raw_query=raw_text,
                user_id=user_id,
                chat_id=chat_id,
                username=username,
                update_id=update_id,
                request_id=effective_req_id,
                resolved_intent="UNAUTHORIZED",
                execution_path=ExecutionPath.FAST,
            )
            self.request_store.mark_failed(effective_req_id, "Unauthorized user/chat")
            return "⛔ This Telegram account/chat is not authorized to use Scheme-Intel. (Unauthorized)"

        # 1b. Check for Watchlist Proposal Callbacks (YES / NO)
        if raw_text.startswith("proposal:"):
            parts = raw_text.split(":")
            if len(parts) >= 3:
                action = parts[1].lower()
                prop_id = ":".join(parts[2:])
                disc_store = DynamicDiscoveryStore()

                if not self.is_admin(user_id=user_id, chat_id=chat_id):
                    logger.warning("[TELEGRAM] Unauthorized proposal action '%s' by user=%s", action, user_id)
                    response = RouterResponse("⛔ *Permission Denied*\n\nOnly administrators are authorized to approve or reject watchlist additions.")
                    self.request_store.mark_completed(effective_req_id, response)
                    return response

                if action in ("approve", "yes"):
                    stock = disc_store.approve_proposal(prop_id, admin_id=user_id)
                    if stock:
                        prop = disc_store.get_proposal(prop_id)
                        scfg = SchemeRegistry.get(prop.scheme_id) if prop else None
                        s_name = scfg.name if scfg else (prop.scheme_id.upper() if prop else "SCHEME")
                        score_val = prop.benchmark_score if prop else 0.0
                        contract_val = prop.contract_value_cr if prop else None
                        val_str = f"₹{contract_val:,.1f} Cr" if contract_val else "Tender Award"
                        response = RouterResponse(
                            f"✅ *APPROVED: ADDED TO WATCHLIST*\n\n"
                            f"Stock *{stock.name}* (`{stock.symbol}`) has been officially added to the *{s_name}* watchlist.\n\n"
                            f"• *Benchmark Score:* `{score_val:.1f}/100`\n"
                            f"• *Contract Value:* `{val_str}`\n\n"
                            f"It is now immediately available in `/watchlist`, `/stock {stock.symbol.split('.')[0]}`, and deep research."
                        )
                    else:
                        response = RouterResponse(f"⚠️ Could not approve proposal `{prop_id}` (not found or already resolved).")
                    self.request_store.mark_completed(effective_req_id, response)
                    return response

                elif action in ("reject", "no"):
                    ok = disc_store.reject_proposal(prop_id, admin_id=user_id)
                    if ok:
                        response = RouterResponse(f"❌ *REJECTED*\n\nProposal `{prop_id}` has been rejected and will not be added to the watchlist.")
                    else:
                        response = RouterResponse(f"⚠️ Could not reject proposal `{prop_id}` (not found).")
                    self.request_store.mark_completed(effective_req_id, response)
                    return response

        # 1c. Check for Admin Proposals Commands
        if raw_text.lower().startswith("/proposals"):
            if not self.is_admin(user_id=user_id, chat_id=chat_id):
                response = RouterResponse("⛔ `/proposals` is restricted to administrators.")
                self.request_store.mark_completed(effective_req_id, response)
                return response
            disc_store = DynamicDiscoveryStore()
            props = disc_store.list_proposals(limit=10)
            if not props:
                response = RouterResponse("📋 *PROPOSALS ARCHIVE*\n\nNo candidate proposals found in database.")
            else:
                lines = ["📋 *RECENT CANDIDATE PROPOSALS*", ""]
                for p in props:
                    status_icon = "⏳" if p.status == "PENDING_ADMIN_APPROVAL" else ("✅" if p.status == "APPROVED" else "❌")
                    lines.append(f"{status_icon} `{p.proposal_id}`\n• *{p.name}* (`{p.symbol}`) | Score: `{p.benchmark_score:.1f}/100`\n• Status: `{p.status}` | Scheme: `{p.scheme_id}`\n")
                lines.append("_Use `/proposal <id>` to inspect full unredacted audit breakdown._")
                response = RouterResponse("\n".join(lines))
            self.request_store.mark_completed(effective_req_id, response)
            return response

        if raw_text.lower().startswith(("/proposal ", "/admin_audit ")):
            if not self.is_admin(user_id=user_id, chat_id=chat_id):
                response = RouterResponse("⛔ Detailed audit reports are restricted to administrators.")
                self.request_store.mark_completed(effective_req_id, response)
                return response
            target_id = raw_text.split(None, 1)[1].strip()
            disc_store = DynamicDiscoveryStore()
            audit = disc_store.get_confidential_audit(target_id, is_admin=True)
            if audit.status == "NOT_FOUND":
                response = RouterResponse(f"⚠️ Proposal/Stock `{target_id}` not found in discovery archives.")
            else:
                bd = audit.score_breakdown or {}
                val_txt = f"₹{audit.contract_value_cr:,.1f} Cr" if audit.contract_value_cr else "N/A"
                lines = [
                    f"🔒 *CONFIDENTIAL ADMIN AUDIT REPORT*",
                    f"*{audit.name}* (`{audit.symbol}`) — Scheme: `{audit.scheme_id}`",
                    f"Status: `{audit.status}`",
                    "",
                    f"🎯 *Benchmark Score:* `{audit.benchmark_score or 'N/A'}/100`",
                    f"• Scheme Relevance: `{bd.get('scheme_relevance', 'N/A')}/25`",
                    f"• News Coverage: `{bd.get('news_coverage', 'N/A')}/20`",
                    f"• Contract Value: `{bd.get('contract_value', 'N/A')}/25` ({val_txt})",
                    f"• Growth Potential: `{bd.get('growth_potential', 'N/A')}/15`",
                    f"• AI Deterministic: `{bd.get('ai_deterministic', 'N/A')}/15`",
                    "",
                    f"📄 *Confidential AI Rationale:*",
                    f"{audit.confidential_ai_reasoning or 'N/A'}",
                ]
                response = RouterResponse("\n".join(lines))
            self.request_store.mark_completed(effective_req_id, response)
            return response

        # 2. Determine User Session & Active Scheme
        effective_uid = str(user_id or chat_id or "default_user")
        licensed_schemes = self.entitlement_service.get_licensed_schemes(user_id=user_id, chat_id=chat_id)
        default_for_user = "gobardhan"
        if licensed_schemes and "gobardhan" not in licensed_schemes:
            default_for_user = licensed_schemes[0]
        active_scheme = self.session_store.get_active_scheme(effective_uid, default_scheme=default_for_user)

        # 3. Intent & Execution Path Resolution
        intent: ResolvedIntent = IntentResolver.resolve(raw_text, active_scheme=active_scheme)
        if intent.intent_type in (
            IntentType.STOCK_LOOKUP,
            IntentType.STOCK_WHY,
            IntentType.STOCK_WHAT,
            IntentType.STOCK_WHEN,
            IntentType.STOCK_PROMPT,
            IntentType.STOCK_WHY_PROMPT,
            IntentType.STOCK_WHAT_PROMPT,
            IntentType.STOCK_WHEN_PROMPT,
        ):
            target_scheme = (active_scheme or default_for_user).strip().lower()
        else:
            target_scheme = (
                (intent.scheme_id or "").strip().lower()
                or (active_scheme or "").strip().lower()
                or default_for_user
            )
        logger.info("[TELEGRAM] Query resolved: '%s' -> intent=%s, symbol=%s, scheme=%s, target_scheme=%s", raw_text, intent.intent_type.value, intent.symbol or "none", active_scheme, target_scheme)
        logger.info("[TELEGRAM] Execution path: %s", intent.execution_path.value)
        if intent.symbol:
            logger.info("[TELEGRAM] Snapshot lookup=%s", intent.symbol)

        # 4. Handle Scheme Navigation and Context Intents
        if intent.intent_type == IntentType.SWITCH_SCHEME:
            target = (intent.scheme_id or intent.parameters.get("target_scheme", "")).strip().lower()
            if not target:
                licensed_ids = self.entitlement_service.get_licensed_schemes(user_id=user_id, chat_id=chat_id)
                licensed_schemes = [SchemeRegistry.get(sid) for sid in licensed_ids if SchemeRegistry.get(sid)]
                response = RouterResponse(
                    render_schemes_select_menu(licensed_schemes),
                    reply_markup=get_schemes_inline_keyboard(licensed_schemes),
                )
                self.request_store.mark_completed(effective_req_id, response)
                return response

            if target not in SchemeRegistry.list_scheme_ids():
                response = RouterResponse(render_unknown_scheme(target))
                self.request_store.mark_completed(effective_req_id, response)
                return response

            # Hard licensing gate before switching - NEVER alter session if unauthorized
            authorized, reason = self.entitlement_service.authorize_access(
                scheme_id=target,
                user_id=user_id,
                chat_id=chat_id,
            )
            if not authorized:
                logger.warning("[TELEGRAM] User %s switch to %s blocked: %s", effective_uid, target, reason)
                response = RouterResponse(f"⛔ *ACCESS DENIED*\n\nYou do not have an active license for scheme `{target}`.\n_{reason}_")
                self.request_store.mark_completed(effective_req_id, response)
                return response

            # Persist session switch
            cid = self.entitlement_service.resolve_customer(user_id=user_id, chat_id=chat_id)
            self.session_store.set_active_scheme(effective_uid, target, customer_id=cid)
            scfg = SchemeRegistry.get(target)
            text = render_scheme_header_menu(scfg, switched=True)
            markup = get_scheme_inline_keyboard(target)
            response = RouterResponse(text, reply_markup=markup)
            self.request_store.mark_completed(effective_req_id, response)
            return response

        if intent.intent_type == IntentType.SCHEMES:
            licensed_ids = self.entitlement_service.get_licensed_schemes(user_id=user_id, chat_id=chat_id)
            if not licensed_ids:
                response = RouterResponse("⛔ *ACCESS DENIED*\n\nYou do not have an active license for any scheme. Please contact your administrator.")
                self.request_store.mark_completed(effective_req_id, response)
                return response
            licensed_schemes = [SchemeRegistry.get(sid) for sid in licensed_ids if SchemeRegistry.get(sid)]
            response = RouterResponse(
                render_schemes_select_menu(licensed_schemes),
                reply_markup=get_schemes_inline_keyboard(licensed_schemes),
            )
            self.request_store.mark_completed(effective_req_id, response)
            return response

        # 5. Hard Commercial Entitlement Gate Before Scheme Data Retrieval
        if intent.intent_type not in (
            IntentType.START,
            IntentType.HELP,
            IntentType.HEALTH_CHECK,
            IntentType.SCHEMES,
            IntentType.UNKNOWN,
            IntentType.STOCK_WHY_PROMPT,
            IntentType.STOCK_WHAT_PROMPT,
            IntentType.STOCK_WHEN_PROMPT,
            IntentType.STOCK_PROMPT,
        ):
            # For scheme-scoped queries, check target_scheme (callback scheme takes precedence over active_scheme)
            check_scheme = target_scheme
            check_feat = "research" if (intent.execution_path == ExecutionPath.RESEARCH or intent.intent_type == IntentType.RESEARCH_REQUEST) else None

            authorized, reason = self.entitlement_service.authorize_access(
                scheme_id=check_scheme,
                user_id=user_id,
                chat_id=chat_id,
                feature=check_feat,
            )
            if not authorized:
                logger.warning("[AUTH] Blocked access to %s for user %s: %s", check_scheme, effective_uid, reason)
                response = RouterResponse(f"⛔ *ACCESS DENIED*\n\nYou do not have an active license for scheme `{check_scheme}`.\n_{reason}_")
                self.request_store.mark_completed(effective_req_id, response)
                return response

            # Align session to authorized target_scheme if explicit scheme was indicated (not for stock queries)
            if (
                intent.intent_type not in (
                    IntentType.STOCK_LOOKUP,
                    IntentType.STOCK_WHY,
                    IntentType.STOCK_WHAT,
                    IntentType.STOCK_WHEN,
                    IntentType.STOCK_PROMPT,
                    IntentType.STOCK_WHY_PROMPT,
                    IntentType.STOCK_WHAT_PROMPT,
                    IntentType.STOCK_WHEN_PROMPT,
                )
                and intent.scheme_id
                and target_scheme != active_scheme
            ):
                cid = self.entitlement_service.resolve_customer(user_id=user_id, chat_id=chat_id)
                self.session_store.set_active_scheme(effective_uid, target_scheme, customer_id=cid)
                active_scheme = target_scheme

        if intent.intent_type == IntentType.SCHEME_MENU:
            scfg = SchemeRegistry.get(target_scheme)
            response = RouterResponse(
                render_scheme_header_menu(scfg),
                reply_markup=get_scheme_inline_keyboard(target_scheme),
            )
            self.request_store.mark_completed(effective_req_id, response)
            return response

        if intent.intent_type == IntentType.RESEARCH_PROMPT:
            scfg = SchemeRegistry.get(target_scheme)
            response = RouterResponse(
                render_research_prompt_card(scheme_cfg=scfg, scheme_id=target_scheme),
                reply_markup=get_back_and_switch_inline_keyboard(target_scheme),
            )
            self.request_store.mark_completed(effective_req_id, response)
            return response

        if intent.intent_type == IntentType.INTELLIGENCE_LOOKUP:
            scfg = SchemeRegistry.get(target_scheme)
            status, snapshot, _ = self.retriever.get_status(scheme_id=target_scheme)
            response = RouterResponse(
                render_intelligence_card(target_scheme, snapshot=snapshot, scheme_cfg=scfg),
                reply_markup=get_back_and_switch_inline_keyboard(target_scheme),
            )
            self.request_store.mark_completed(effective_req_id, response)
            return response

        # 6. Persistent Request Logging BEFORE Processing
        self.request_store.log_request(
            raw_query=raw_text,
            user_id=user_id,
            chat_id=chat_id,
            username=username,
            update_id=update_id,
            normalized_query=intent.normalized_query,
            resolved_intent=intent.intent_type.value,
            execution_path=intent.execution_path,
            request_id=effective_req_id,
        )

        # 7. Route Message by Execution Path
        if intent.execution_path == ExecutionPath.RESEARCH or intent.intent_type == IntentType.RESEARCH_REQUEST:
            return self._handle_research(intent, user_id=user_id, chat_id=chat_id, request_id=effective_req_id, active_scheme=target_scheme)

        if intent.execution_path == ExecutionPath.WORKFLOW or intent.intent_type == IntentType.COMPLEX_QUERY:
            return self._handle_workflow_query(intent, user_id=user_id, chat_id=chat_id, request_id=effective_req_id, active_scheme=target_scheme)

        # Default: Path A (FAST)
        response = self._handle_fast_query(intent, active_scheme=target_scheme, user_id=user_id, chat_id=chat_id)
        self.request_store.mark_completed(effective_req_id, response)
        return response

    def _handle_workflow_query(
        self,
        intent: ResolvedIntent,
        user_id: Optional[str] = None,
        chat_id: Optional[str] = None,
        request_id: Optional[str] = None,
        active_scheme: str = "gobardhan",
    ) -> str:
        """
        Handle Path B (Complex / Natural Language query):
        1. Logs request and marks as ROUTED.
        2. Dispatches repository_dispatch to trigger 04-telegram-query.yml.
        3. Returns immediate acknowledgement sent strictly to original chat_id.
        """
        req_id = request_id or self.request_store.generate_request_id()
        target_chat = str(chat_id or user_id or "default")

        logger.info(
            "[TELEGRAM ROUTER] Routing complex query to GitHub Workflow: request_id=%s, chat_id=%s, query='%s'",
            req_id,
            target_chat,
            intent.raw_query[:50],
        )

        # Update status to ROUTED
        self.request_store.update_status(
            request_id=req_id,
            status=RequestStatus.ROUTED,
            resolved_intent=intent.intent_type.value,
            execution_path=ExecutionPath.WORKFLOW,
        )

        # Trigger GitHub Actions repository_dispatch
        dispatch_res = self.dispatcher.dispatch_query(
            request_id=req_id,
            chat_id=target_chat,
            query=intent.raw_query,
            user_id=user_id,
            normalized_query=intent.normalized_query,
            intent=intent.intent_type.value,
            scheme_id=intent.scheme_id or active_scheme,
            symbol=intent.symbol,
        )

        if not dispatch_res.get("success"):
            logger.warning(
                "[TELEGRAM ROUTER] Workflow dispatch reported: %s",
                dispatch_res.get("error", "Unknown dispatch issue"),
            )

        # Immediate acknowledgement returned ONLY to originating chat
        return (
            "🔎 *Request received.*\n\n"
            f"*Request ID:* `{req_id}`\n\n"
            "I'm processing this against the latest Scheme-Intel intelligence."
        )

    def _handle_research(
        self,
        intent: ResolvedIntent,
        user_id: Optional[str] = None,
        chat_id: Optional[str] = None,
        request_id: Optional[str] = None,
        active_scheme: str = "gobardhan",
    ) -> str:
        """Enqueue asynchronous research task and return immediate acknowledgement."""
        question = intent.parameters.get("question", "").strip()
        if not question:
            scfg = SchemeRegistry.get(active_scheme)
            return RouterResponse(
                render_research_prompt_card(scheme_cfg=scfg, scheme_id=active_scheme),
                reply_markup=get_back_and_switch_inline_keyboard(active_scheme),
            )

        # Research Boundary Interception: Check if user asks about a company from another scheme
        stocks_in_q = IntentResolver.find_all_stocks_in_text(question)
        active_cfg = SchemeRegistry.get(active_scheme)
        for stock, s_id in stocks_in_q:
            if active_cfg and not active_cfg.is_company_in_universe(stock.symbol):
                s_name = active_cfg.name.split("(")[0].strip()
                ticker = stock.symbol.split(".")[0]
                return RouterResponse(
                    f"That company ({ticker}) is not in the current {s_name} watchlist/context. Use /schemes to switch scheme."
                )

        # Rate limit check for research requests
        uid = str(user_id or chat_id or "default")
        now = time.time()
        last_req = self._user_last_research.get(uid, 0.0)
        if (now - last_req) < self.research_cooldown_seconds:
            wait_s = int(self.research_cooldown_seconds - (now - last_req))
            return RouterResponse(f"⏳ *Research Rate Limit Reached.*\nPlease wait {wait_s}s before submitting another research request.")

        self._user_last_research[uid] = now

        # Enqueue job in persistent storage
        scheme_id = (intent.scheme_id or active_scheme or "gobardhan").strip().lower()
        job = self.research_queue.enqueue_job(
            question=question,
            user_id=str(user_id) if user_id else None,
            chat_id=str(chat_id) if chat_id else None,
            scheme_id=scheme_id,
        )

        if request_id:
            self.request_store.update_status(
                request_id=request_id,
                status=RequestStatus.ROUTED,
                resolved_intent=intent.intent_type.value,
                execution_path=ExecutionPath.RESEARCH,
            )

        return RouterResponse(format_research_acknowledgement(job.job_id, question=question))

    def _handle_fast_query(
        self,
        intent: ResolvedIntent,
        active_scheme: str = "gobardhan",
        user_id: Optional[str] = None,
        chat_id: Optional[str] = None,
    ) -> RouterResponse:
        """Execute fast, structured memory retrieval from loaded snapshot (<100ms)."""
        if intent.intent_type in (
            IntentType.STOCK_LOOKUP,
            IntentType.STOCK_WHY,
            IntentType.STOCK_WHAT,
            IntentType.STOCK_WHEN,
            IntentType.STOCK_PROMPT,
            IntentType.STOCK_WHY_PROMPT,
            IntentType.STOCK_WHAT_PROMPT,
            IntentType.STOCK_WHEN_PROMPT,
        ):
            target_scheme = (active_scheme or "gobardhan").strip().lower()
        else:
            target_scheme = (intent.scheme_id or active_scheme or "gobardhan").strip().lower()
        status, snapshot, status_msg = self.retriever.get_status(scheme_id=target_scheme)

        if intent.intent_type == IntentType.START:
            text = render_start_card()
            markup = {
                "inline_keyboard": [
                    [{"text": "📊 SCHEMES", "callback_data": "/schemes"}],
                    [
                        {"text": "📋 WATCHLIST", "callback_data": f"scheme_action:watchlist:{target_scheme}"},
                        {"text": "📈 TRADES", "callback_data": f"scheme_action:trades:{target_scheme}"},
                    ],
                    [
                        {"text": "🧠 RESEARCH", "callback_data": f"scheme_action:research:{target_scheme}"},
                        {"text": "📰 INTELLIGENCE", "callback_data": f"scheme_action:intelligence:{target_scheme}"},
                    ],
                ]
            }
            return RouterResponse(text, reply_markup=markup)

        if intent.intent_type == IntentType.HELP:
            return RouterResponse(render_help_card())

        if intent.intent_type == IntentType.STOCK_WHY_PROMPT:
            return RouterResponse(render_stock_prompt_card("/why"))

        if intent.intent_type == IntentType.STOCK_WHAT_PROMPT:
            return RouterResponse(render_stock_prompt_card("/what"))

        if intent.intent_type == IntentType.STOCK_WHEN_PROMPT:
            return RouterResponse(render_stock_prompt_card("/when"))

        if intent.intent_type == IntentType.HEALTH_CHECK:
            pending_jobs = len(self.research_queue.list_jobs(status="QUEUED"))
            running_jobs = len(self.research_queue.list_jobs(status="RUNNING"))
            return RouterResponse(render_health_card(
                telegram_status="OK",
                snapshot_status=status.value,
                snapshot_age=snapshot.get_age_display() if snapshot else "N/A",
                queue_status="OK",
                worker_status="ACTIVE",
                active_jobs=pending_jobs + running_jobs,
            ))

        is_stale = (status == SnapshotHealthStatus.STALE)

        if intent.intent_type == IntentType.WATCHLIST:
            companies = self.retriever.get_watchlist(scheme_id=target_scheme)
            scfg = SchemeRegistry.get(target_scheme)
            s_name = scfg.name if scfg else target_scheme
            text = render_watchlist_card(companies, is_stale=is_stale, scheme_name=s_name, scheme_id=target_scheme)
            markup = get_back_and_switch_inline_keyboard(target_scheme)
            return RouterResponse(text, reply_markup=markup)

        if intent.intent_type == IntentType.MOAT_LOOKUP:
            from ..schemes.pharma_cdmo.cards import render_moat_card
            sym = intent.parameters.get("symbol") or intent.symbol or ""
            return RouterResponse(render_moat_card(sym), reply_markup=get_back_and_switch_inline_keyboard("pharma_cdmo"))

        if intent.intent_type == IntentType.TIMELINE_LOOKUP:
            from ..schemes.pharma_cdmo.cards import render_timeline_card
            return RouterResponse(render_timeline_card(), reply_markup=get_back_and_switch_inline_keyboard("pharma_cdmo"))

        if intent.intent_type == IntentType.BLOCKERS_LOOKUP:
            from ..schemes.pharma_cdmo.cards import render_blockers_card
            return RouterResponse(render_blockers_card(), reply_markup=get_back_and_switch_inline_keyboard("pharma_cdmo"))

        if intent.intent_type == IntentType.SCHEME_LOOKUP:
            scheme_id = target_scheme
            if scheme_id == "pharma_cdmo":
                from ..schemes.pharma_cdmo.cards import render_pharma_cdmo_scheme_overview
                text = render_pharma_cdmo_scheme_overview(is_stale=is_stale)
                return RouterResponse(text, reply_markup=get_back_and_switch_inline_keyboard(target_scheme))
            scheme = self.retriever.get_scheme(scheme_id)
            if not scheme:
                return RouterResponse(render_unknown_scheme(scheme_id))
            text = render_scheme_card(scheme, is_stale=is_stale)
            markup = get_back_and_switch_inline_keyboard(target_scheme)
            return RouterResponse(text, reply_markup=markup)

        if status == SnapshotHealthStatus.MISSING or not snapshot:
            return RouterResponse(render_snapshot_missing())

        if status == SnapshotHealthStatus.INVALID:
            return RouterResponse(render_snapshot_invalid(status_msg))

        if intent.intent_type in (IntentType.STOCK_LOOKUP, IntentType.STOCK_WHY, IntentType.STOCK_WHAT, IntentType.STOCK_WHEN):
            target_symbol = intent.symbol or intent.parameters.get("unresolved_symbol", "")
            comp = self.retriever.get_company(target_symbol, scheme_id=target_scheme)
            if not comp:
                return RouterResponse(render_unknown_stock(target_symbol or "query", scheme_id=target_scheme))

            if intent.intent_type == IntentType.STOCK_WHY:
                text = render_why_card(comp, is_stale=is_stale)
            elif intent.intent_type == IntentType.STOCK_WHAT:
                text = render_what_card(comp, is_stale=is_stale)
            elif intent.intent_type == IntentType.STOCK_WHEN:
                text = render_when_card(comp, is_stale=is_stale)
            else:
                text = render_stock_card(comp, is_stale=is_stale)
            return RouterResponse(text, reply_markup=get_back_and_switch_inline_keyboard(target_scheme))

        if intent.intent_type == IntentType.SETUPS_LOOKUP:
            setups = self.retriever.get_qualified_setups(scheme_id=target_scheme)
            text = render_setups_card(setups, is_stale=is_stale, updated_str=snapshot.generated_at if snapshot else "")
            return RouterResponse(text, reply_markup=get_back_and_switch_inline_keyboard(target_scheme))

        if intent.intent_type == IntentType.WAITING_LOOKUP:
            waiting = self.retriever.get_waiting_setups(scheme_id=target_scheme)
            text = render_waiting_card(waiting, is_stale=is_stale)
            return RouterResponse(text, reply_markup=get_back_and_switch_inline_keyboard(target_scheme))

        if intent.intent_type == IntentType.OUTCOMES_LOOKUP or intent.intent_type == IntentType.PERFORMANCE_LOOKUP:
            perf = self.retriever.get_performance(scheme_id=target_scheme)
            return RouterResponse(render_performance_card(perf, is_stale=is_stale))

        if intent.intent_type == IntentType.BENCHMARK_LOOKUP:
            bench = self.retriever.get_benchmark(scheme_id=target_scheme)
            return RouterResponse(render_benchmark_card(bench, is_stale=is_stale))

        # Default fallback for unmapped queries - NEVER echo user input
        return RouterResponse(render_help_card())
