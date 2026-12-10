"""原始录入行解析、稳定排序与合法有效版本/精确重复归并。

本模块实现 CONTRACT.md 第 1、2 节。主实现与 ``tools/reference_recompute.py``
各自独立实现同一规则；这里的函数是生产管线使用的版本。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from .contract import SLOT_INDEX

VALID_STATES = ("valid", "superseded", "void")
EFFECTIVE_STATE = "valid"


class DataContractError(ValueError):
    """录入数据违反合同（缺字段、非法时点/状态、负计数等）。"""


@dataclass(frozen=True)
class Entry:
    """一条实际录入的上传行（整数计数原样保留）。"""

    record_id: str
    observation_id: str
    group_id: str
    slot: str
    visit_seq: int
    count: int
    recorder_id: str
    version: int
    state: str
    uploaded_at: str

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "Entry":
        try:
            slot = str(row["slot"])
            if slot not in SLOT_INDEX:
                raise DataContractError(f"未知采样时点: {slot!r}")
            state = str(row["state"])
            if state not in VALID_STATES:
                raise DataContractError(f"非法版本状态: {state!r}")
            count = int(row["count"])
            if count < 0:
                raise DataContractError(f"计数必须非负: {count}")
            version = int(row["version"])
            if version < 1:
                raise DataContractError(f"版本号必须 ≥1: {version}")
            visit_seq = int(row.get("visit_seq", 1))
            if visit_seq < 1:
                raise DataContractError(f"visit_seq 必须 ≥1: {visit_seq}")
            return cls(
                record_id=str(row["record_id"]),
                observation_id=str(row["observation_id"]),
                group_id=str(row["group_id"]),
                slot=slot,
                visit_seq=visit_seq,
                count=count,
                recorder_id=str(row.get("recorder_id", "UNKNOWN")),
                version=version,
                state=state,
                uploaded_at=str(row.get("uploaded_at", "")),
            )
        except KeyError as exc:  # pragma: no cover - 防御性
            raise DataContractError(f"录入行缺少字段 {exc.args[0]}: {row!r}") from exc

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "observation_id": self.observation_id,
            "group_id": self.group_id,
            "slot": self.slot,
            "visit_seq": self.visit_seq,
            "count": self.count,
            "recorder_id": self.recorder_id,
            "version": self.version,
            "state": self.state,
            "uploaded_at": self.uploaded_at,
        }


@dataclass(frozen=True)
class CanonicalObs:
    """归并后一条物理走访的合法有效计数（每个 observation_id 至多一条）。"""

    observation_id: str
    group_id: str
    slot: str
    visit_seq: int
    count: int
    duplicate_uploads: int = 1
    arbitrated: bool = False
    source_record_ids: tuple[str, ...] = field(default_factory=tuple)


def entry_sort_key(e: Entry) -> tuple[Any, ...]:
    """合同规定的稳定排序键（时点顺序优先，其余字典序/数值）。"""
    return (
        SLOT_INDEX[e.slot],
        e.group_id,
        e.observation_id,
        e.visit_seq,
        e.version,
        e.record_id,
    )


def sort_entries(rows: Iterable[dict[str, Any] | Entry]) -> list[Entry]:
    """解析并按合同键做稳定排序。"""
    entries = [r if isinstance(r, Entry) else Entry.from_dict(r) for r in rows]
    # Python sort 稳定；键中已含全部唯一标识，结果对输入顺序不敏感。
    return sorted(entries, key=entry_sort_key)


@dataclass
class DedupAudit:
    raw_rows: int = 0
    valid_rows: int = 0
    superseded_excluded: int = 0
    void_excluded: int = 0
    observation_ids: int = 0
    canonical_observations: int = 0
    exact_duplicate_collapsed: int = 0   # 因精确重复而合并掉的有效行数
    arbitrated_conflicts: int = 0
    observations_without_valid_version: int = 0  # 只有失效版本、无合法有效行的观测

    def as_dict(self) -> dict[str, int]:
        return {
            "raw_rows": self.raw_rows,
            "valid_rows": self.valid_rows,
            "superseded_excluded": self.superseded_excluded,
            "void_excluded": self.void_excluded,
            "observation_ids": self.observation_ids,
            "canonical_observations": self.canonical_observations,
            "exact_duplicate_collapsed": self.exact_duplicate_collapsed,
            "arbitrated_conflicts": self.arbitrated_conflicts,
            "observations_without_valid_version": self.observations_without_valid_version,
        }


def resolve_observations(rows: Iterable[dict[str, Any] | Entry]) -> tuple[list[CanonicalObs], DedupAudit]:
    """按 CONTRACT.md 第 2 节把原始行归并为规范观测列表（输出按合同键稳定排序）。"""
    entries = sort_entries(rows)
    audit = DedupAudit(raw_rows=len(entries))

    by_obs: dict[str, list[Entry]] = {}
    for e in entries:
        if e.state == "superseded":
            audit.superseded_excluded += 1
        elif e.state == "void":
            audit.void_excluded += 1
        elif e.state == EFFECTIVE_STATE:
            audit.valid_rows += 1
        by_obs.setdefault(e.observation_id, []).append(e)

    audit.observation_ids = len(by_obs)
    canonical: list[CanonicalObs] = []

    for obs_id in sorted(by_obs):  # 稳定的观测 ID 顺序
        obs_rows = by_obs[obs_id]
        effective = [e for e in obs_rows if e.state == EFFECTIVE_STATE]
        if not effective:
            audit.observations_without_valid_version += 1
            continue

        counts = {e.count for e in effective}
        if len(counts) == 1:
            # 精确重复（两名记录员上传同一观测，或同计数的重复提交）：保留一条。
            kept = effective[0]  # entries 已按稳定键排序，取键最小者
            audit.exact_duplicate_collapsed += len(effective) - 1
            canonical.append(
                CanonicalObs(
                    observation_id=obs_id,
                    group_id=kept.group_id,
                    slot=kept.slot,
                    visit_seq=kept.visit_seq,
                    count=kept.count,
                    duplicate_uploads=len(effective),
                    arbitrated=False,
                    source_record_ids=tuple(e.record_id for e in effective),
                )
            )
        else:
            # 冲突上传：最大 version，tie 取 record_id 字典序最小。
            winner = sorted(effective, key=lambda e: (-e.version, e.record_id))[0]
            audit.arbitrated_conflicts += 1
            canonical.append(
                CanonicalObs(
                    observation_id=obs_id,
                    group_id=winner.group_id,
                    slot=winner.slot,
                    visit_seq=winner.visit_seq,
                    count=winner.count,
                    duplicate_uploads=len(effective),
                    arbitrated=True,
                    source_record_ids=tuple(e.record_id for e in effective),
                )
            )

    # 规范列表再按 (slot, group, visit, obs) 稳定排序，供统计逐位可复现。
    canonical.sort(
        key=lambda o: (
            SLOT_INDEX[o.slot],
            o.group_id,
            o.visit_seq,
            o.observation_id,
        )
    )
    audit.canonical_observations = len(canonical)
    return canonical, audit


def entries_to_jsonable(entries: list[Entry]) -> list[dict[str, Any]]:
    return [e.to_dict() for e in entries]
