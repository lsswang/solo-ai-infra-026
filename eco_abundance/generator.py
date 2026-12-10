"""固定种子合成群组计数面板生成器（局部可复跑，无外部依赖）。

每个种子生成 120 组 × 6 时点的“实际录入行”，其中包含：
- 组效应、组×时点交互、整回合走访噪声（整数计数，已知超总体真值）；
- 约 4% 的异常高站点（固定 +30 抬升，跨时点持续）；
- 一次走访由两名记录员上传的精确重复行；
- 版本更正链（旧版 superseded + 新版 valid）与作废行（void）。

种子集合固定为 contract.SEEDS（40 颗），生成结果只依赖种子与本文件常量。
"""
from __future__ import annotations

import random
from typing import Any

from .contract import (
    ANOMALY_PROB,
    ANOMALY_SHIFT,
    PANEL_GROUPS,
    SLOTS,
    SLOT_DATES,
    SUPERPOP_SLOT_MEAN,
    SUPERPOP_CHANGE,
    TREND_BY_SLOT,
)
from .model import resolve_observations


def _ts(slot: str, g_idx: int, k: int, extra_minutes: int = 0) -> str:
    """确定性时间戳（不读取当前时钟，保证可重放）。"""
    day = SLOT_DATES[slot]
    minute = (g_idx * 7 + k * 13 + extra_minutes) % 60
    hour = 8 + ((g_idx + k + extra_minutes // 60) % 9)
    return f"{day}T{hour:02d}:{minute:02d}:00Z"


def generate_panel(seed: int, *, n_groups: int = PANEL_GROUPS) -> dict[str, Any]:
    rng = random.Random(seed)
    dataset_id = f"PANEL-{seed}"
    entries: list[dict[str, Any]] = []
    realized_latent: list[float] = [0.0] * len(SLOTS)
    anomaly_groups: list[str] = []

    for gi in range(n_groups):
        gid = f"G{gi + 1:03d}"
        a_effect = rng.choice((-4, -2, 0, 2, 4))
        is_anomaly = rng.random() < ANOMALY_PROB
        shift = ANOMALY_SHIFT if is_anomaly else 0
        if is_anomaly:
            anomaly_groups.append(gid)
        rec_primary = rng.randint(1, 6)

        for ti, slot in enumerate(SLOTS):
            u = rng.choice((-2, -1, 0, 1, 2))
            lam = TREND_BY_SLOT[ti] + a_effect + shift + u
            realized_latent[ti] += lam
            k_visits = rng.choices((1, 2, 3), weights=(5, 3, 2), k=1)[0]

            for k in range(1, k_visits + 1):
                noise = rng.choice((-2, -1, 0, 1, 2))
                y_final = max(0, lam + noise)
                obs_id = f"O-{seed}-{gid}-{slot}-V{k}"
                base_rec = f"R-{seed}-{gid}-{slot}-V{k}"
                corrected = rng.random() < 0.06
                duplicated = rng.random() < 0.30
                voided_extra = rng.random() < 0.03

                if corrected:
                    # 版本链：v1 是被取代的错误录入，v2 为合法有效计数。
                    y_v1 = max(0, y_final + rng.choice((-3, -2, 2, 3)))
                    entries.append({
                        "record_id": f"{base_rec}-P1",
                        "observation_id": obs_id,
                        "group_id": gid,
                        "slot": slot,
                        "visit_seq": k,
                        "count": y_v1,
                        "recorder_id": f"REC-{rec_primary:02d}",
                        "version": 1,
                        "state": "superseded",
                        "uploaded_at": _ts(slot, gi, k),
                    })
                    entries.append({
                        "record_id": f"{base_rec}-C2",
                        "observation_id": obs_id,
                        "group_id": gid,
                        "slot": slot,
                        "visit_seq": k,
                        "count": y_final,
                        "recorder_id": f"REC-{rec_primary:02d}",
                        "version": 2,
                        "state": "valid",
                        "uploaded_at": _ts(slot, gi, k, 47),
                    })
                    effective_record = f"{base_rec}-C2"
                    effective_version = 2
                    effective_recorder = rec_primary
                else:
                    entries.append({
                        "record_id": f"{base_rec}-P",
                        "observation_id": obs_id,
                        "group_id": gid,
                        "slot": slot,
                        "visit_seq": k,
                        "count": y_final,
                        "recorder_id": f"REC-{rec_primary:02d}",
                        "version": 1,
                        "state": "valid",
                        "uploaded_at": _ts(slot, gi, k),
                    })
                    effective_record = f"{base_rec}-P"
                    effective_version = 1
                    effective_recorder = rec_primary

                if duplicated:
                    # 两名记录员上传同一观测：实质字段（含计数）完全相同，仅上传行不同。
                    rec2 = ((effective_recorder + rng.randint(1, 5) - 1) % 6) + 1
                    entries.append({
                        "record_id": f"{base_rec}-DUP",
                        "observation_id": obs_id,
                        "group_id": gid,
                        "slot": slot,
                        "visit_seq": k,
                        "count": y_final,
                        "recorder_id": f"REC-{rec2:02d}",
                        "version": effective_version,
                        "state": "valid",
                        "uploaded_at": _ts(slot, gi, k, 37),
                    })

                if voided_extra:
                    # 一条作废的额外上传（不参与合法口径）。
                    entries.append({
                        "record_id": f"{base_rec}-X",
                        "observation_id": obs_id,
                        "group_id": gid,
                        "slot": slot,
                        "visit_seq": k,
                        "count": max(0, y_final + 5),
                        "recorder_id": f"REC-{rng.randint(1, 6):02d}",
                        "version": 1,
                        "state": "void",
                        "uploaded_at": _ts(slot, gi, k, 12),
                    })

    realized_slot_mean = [v / n_groups for v in realized_latent]
    canonical, audit = resolve_observations(entries)

    return {
        "dataset_id": dataset_id,
        "kind": "panel",
        "seed": seed,
        "contract_version": "ECO-ABUNDANCE-CONTRACT/1.0.0",
        "area_id": "PA-ALPHA",
        "areas": [{"area_id": "PA-ALPHA", "name": "试点甲区域", "group_ids": [f"G{i + 1:03d}" for i in range(n_groups)]}],
        "slots": list(SLOTS),
        "entries": entries,
        "truth": {
            "target": "superpopulation_slot_mean",
            "slot_mean": list(SUPERPOP_SLOT_MEAN),
            "change_t06_minus_t01": SUPERPOP_CHANGE,
            "realized_latent_slot_mean": realized_slot_mean,
            "realized_latent_change": realized_latent[5] / n_groups - realized_latent[0] / n_groups,
            "anomaly_prob": ANOMALY_PROB,
            "anomaly_shift": ANOMALY_SHIFT,
            "anomaly_group_ids": anomaly_groups,
        },
        "generation_audit": audit.as_dict(),
        "canonical_count_check": len(canonical),
    }


def generate_all_panels(seeds: tuple[int, ...] | list[int] | None = None) -> list[dict[str, Any]]:
    seeds = tuple(seeds) if seeds is not None else tuple(range(10_000, 10_040))
    return [generate_panel(s) for s in seeds]
