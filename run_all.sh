#!/usr/bin/env bash
# 一键整回合：生成固定样本 → 汇总 → 独立参照 → 验证/场景/覆盖率 → 单元测试。
# 用法：bash run_all.sh [--skip-tests]
set -euo pipefail
cd "$(dirname "$0")"
exec python3 scripts/run_all.py "$@"
