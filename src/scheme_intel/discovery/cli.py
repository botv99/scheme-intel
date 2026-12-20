"""
Command Line Interface for Scheme Intel Discovery Engine.
Run weekly scheduled discovery, view proposals, approve/reject candidates, and inspect confidential audits.
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Optional

from .engine import SchemeDiscoveryEngine
from .store import DynamicDiscoveryStore
from .schedule import should_run_discovery
from ..logger import get_logger

logger = get_logger(__name__)


def main() -> None:
    parser = argparse.ArgumentParser(description="Scheme Intel - Dynamic Watchlist Discovery & Admin Approval Engine")
    parser.add_argument("--run", action="store_true", help="Execute discovery engine")
    parser.add_argument("--scheme", type=str, default=None, help="Specific scheme ID (e.g. gobardhan, samudra_manthan)")
    parser.add_argument("--force", action="store_true", help="Bypass Wednesday check and force execution immediately")
    parser.add_argument("--send-telegram", action="store_true", help="Send interactive [YES/NO] proposal cards to Telegram admin")
    parser.add_argument("--proposals", action="store_true", help="List all candidate proposals in database")
    parser.add_argument("--status", type=str, default=None, help="Filter proposals by status (PENDING_ADMIN_APPROVAL, APPROVED, REJECTED)")
    parser.add_argument("--approve", type=str, default=None, help="Approve a proposal by ID and add to watchlist")
    parser.add_argument("--reject", type=str, default=None, help="Reject a proposal by ID")
    parser.add_argument("--audit", type=str, default=None, help="View audit record for stock symbol or proposal ID")
    parser.add_argument("--admin", action="store_true", help="Reveal unredacted confidential reason in audit view (Admin mode)")
    parser.add_argument("--check-schedule", action="store_true", help="Check if weekly run is due today without running unless due")

    args = parser.parse_args()

    store = DynamicDiscoveryStore()
    engine = SchemeDiscoveryEngine(store=store)

    if args.check_schedule and not args.run:
        proceed, reason = should_run_discovery(force=args.force)
        print(f"Schedule Status: {'DUE' if proceed else 'WAITING'}")
        print(f"Details: {reason}")
        sys.exit(0 if proceed else 1)

    if args.proposals:
        proposals = store.list_proposals(scheme_id=args.scheme, status=args.status)
        print(f"Found {len(proposals)} proposals:")
        for p in proposals:
            print(f"- [{p.status}] {p.proposal_id}: {p.name} ({p.symbol}) -> Scheme: {p.scheme_id}, Score: {p.benchmark_score}/100")
        return

    if args.approve:
        stock = store.approve_proposal(args.approve, admin_id="cli_admin")
        if stock:
            print(f"✅ Successfully APPROVED {args.approve}! Stock '{stock.symbol}' added to {stock.sectors} watchlist.")
        else:
            print(f"❌ Failed approving {args.approve}. Proposal not found.")
        return

    if args.reject:
        ok = store.reject_proposal(args.reject, admin_id="cli_admin")
        if ok:
            print(f"❌ Successfully REJECTED proposal {args.reject}.")
        else:
            print(f"Failed rejecting {args.reject}. Proposal not found.")
        return

    if args.audit:
        report = store.get_confidential_audit(args.audit, is_admin=args.admin)
        print(json.dumps(report.model_dump(), indent=2))
        return

    if args.run or args.check_schedule:
        result = engine.run_discovery(
            scheme_id=args.scheme,
            force=args.force,
            send_telegram=args.send_telegram,
        )
        print(json.dumps(result, indent=2))
        return

    # If no flags passed, display help
    parser.print_help()


if __name__ == "__main__":
    main()
