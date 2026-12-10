"""报告签发：消费实际采样范围与估计，按区域当日可维护状态办理。

- 范围不完整 / 估计缺失 → ``SigningRejected``
- 区域当日 ``maintainable == False`` → ``SigningBlocked``（不产生新签发）
- 通过 → 确定性签发件写入只追加台账与归档目录；历史件始终可查看、不可回写。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .contract import (
    ARCHIVE_DIR,
    CONTRACT_VERSION,
    SIGN_ISSUED_AT,
    SIGN_ISSUER,
    SIGNING_DIR,
    canonical_json,
    sha256_obj,
    sha256_text,
    short_id,
)
from .reports import read_json, write_json


class SigningError(Exception):
    """签发流程基类。"""


class SigningRejected(SigningError):
    """采样范围/估计不满足签发条件。"""


class SigningBlocked(SigningError):
    """区域当日不可维护，闸门拒绝新签发。"""


@dataclass
class SigningRequest:
    request_id: str
    area_id: str
    date: str
    report_id: str
    requester: str = "forest-compartment-office"
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "area_id": self.area_id,
            "date": self.date,
            "report_id": self.report_id,
            "requester": self.requester,
            "note": self.note,
        }


class SigningAuthority:
    def __init__(self, root: str | Path = SIGNING_DIR, *, reset: bool = False,
                 issued_at: str = SIGN_ISSUED_AT, issuer: str = SIGN_ISSUER):
        self.root = Path(root)
        self.archive = self.root / "archive"
        self.archive.mkdir(parents=True, exist_ok=True)
        self.ledger_path = self.root / "ledger.jsonl"
        self.maintain_path = self.root / "maintainability.json"
        self.issued_at = issued_at
        self.issuer = issuer
        if reset:
            for p in self.archive.glob("SIGN-*.json"):
                p.unlink()
            if self.ledger_path.exists():
                self.ledger_path.unlink()
            if self.maintain_path.exists():
                self.maintain_path.unlink()
        self._maintain: dict[str, dict[str, bool]] = self._load_maintain()

    def _load_maintain(self) -> dict[str, dict[str, bool]]:
        if self.maintain_path.exists():
            return read_json(self.maintain_path)
        return {}

    def set_maintainable(self, area_id: str, date: str, maintainable: bool) -> dict[str, Any]:
        """登记/更新试点区域某一天的可维护状态（只改状态，不动任何计数与报告）。"""
        self._maintain.setdefault(area_id, {})[date] = bool(maintainable)
        write_json(self._maintain, self.maintain_path)
        return {"area_id": area_id, "date": date, "maintainable": bool(maintainable)}

    def is_maintainable(self, area_id: str, date: str) -> bool:
        return bool(self._maintain.get(area_id, {}).get(date, False))

    def _append_ledger(self, record: dict[str, Any]) -> None:
        with self.ledger_path.open("a", encoding="utf-8") as f:
            f.write(canonical_json(record) + "\n")

    def sign(self, request: SigningRequest, report: dict[str, Any]) -> dict[str, Any]:
        """办理一桩签发请求；返回签发件。失败抛异常且不留签发记录。"""
        # 1) 消费实际完成的采样范围与相应估计。
        decision = report.get("decision") or {}
        if not decision.get("scope_complete"):
            raise SigningRejected(
                f"请求 {request.request_id} 范围不完整，缺失时点: {decision.get('missing_slots')}"
            )
        if report.get("contract_version") != CONTRACT_VERSION:
            raise SigningRejected(f"合同版本不匹配: {report.get('contract_version')}")
        if not decision.get("recommend_update") and decision.get("alert_level") != "action":
            # 签发是“观测线更新”的办理动作：只有 action 结论才产生更新签发；
            # 但为保留工作流证据，watch/ok 走拒绝（不产生签发）。
            raise SigningRejected(
                f"请求 {request.request_id} 的结论为 {decision.get('alert_level')}，"
                f"未越过更新阈值，不予签发更新"
            )
        if report.get("report_id") != request.report_id:
            raise SigningRejected(
                f"请求报告 ID 不匹配: request={request.report_id} report={report.get('report_id')}"
            )

        # 2) 依试点区域当日可维护状态办理。
        if not self.is_maintainable(request.area_id, request.date):
            self._append_ledger({
                "event": "sign_blocked",
                "request": request.to_dict(),
                "reason": "area_not_maintainable",
                "report_sha256": report.get("result_sha256"),
            })
            raise SigningBlocked(
                f"区域 {request.area_id} 在 {request.date} 不可维护，请求 {request.request_id} 拒绝新签发"
            )

        # 3) 出具确定性签发件（封印覆盖请求 + 报告身份与结果哈希）。
        sign_payload = {
            "contract_version": CONTRACT_VERSION,
            "issuer": self.issuer,
            "issued_at": self.issued_at,
            "request": request.to_dict(),
            "report_id": report["report_id"],
            "report_dataset_id": report.get("dataset_id"),
            "report_dataset_sha256": report.get("dataset_sha256"),
            "report_result_sha256": report.get("result_sha256"),
            "decision": {
                "alert_level": decision.get("alert_level"),
                "recommend_update": decision.get("recommend_update"),
                "relative_change": decision.get("relative_change"),
                "relative_ci95_low": decision.get("relative_ci95_low"),
                "threshold_margin_ci95_low": decision.get("threshold_margin_ci95_low"),
                "scope_complete": decision.get("scope_complete"),
            },
        }
        seal = sha256_obj(sign_payload)
        sign_id = short_id("SIGN", seal)
        signed = {
            **sign_payload,
            "sign_id": sign_id,
            "seal": seal,
            "status": "issued",
        }
        path = self.archive / f"{sign_id}.json"
        if not path.exists():  # 确定性幂等：同一请求+报告只归档一次
            write_json(signed, path)
            self._append_ledger({"event": "sign_issued", "sign_id": sign_id, **sign_payload})
        return signed

    def view_signed(self, sign_id: str) -> dict[str, Any]:
        path = self.archive / f"{sign_id}.json"
        if not path.exists():
            raise KeyError(f"历史签发件不存在: {sign_id}")
        return read_json(path)

    def list_signed(self) -> list[dict[str, Any]]:
        out = []
        for p in sorted(self.archive.glob("SIGN-*.json")):
            out.append(read_json(p))
        return sorted(out, key=lambda s: (s["issued_at"], s["sign_id"]))

    @staticmethod
    def verify_seal(signed: dict[str, Any]) -> bool:
        """重算封印，校验签发件未被篡改（封印覆盖除 sign_id/seal/status 外的载荷）。"""
        seal = signed.get("seal")
        payload = {k: v for k, v in signed.items() if k not in ("sign_id", "seal", "status")}
        return seal == sha256_obj(payload)

    def archive_path(self, sign_id: str) -> Path:
        return self.archive / f"{sign_id}.json"

    def ledger_events(self) -> list[dict[str, Any]]:
        if not self.ledger_path.exists():
            return []
        events = []
        with self.ledger_path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    events.append(json.loads(line))
        return events
