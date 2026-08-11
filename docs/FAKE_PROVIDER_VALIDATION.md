# Fake Provider Validation

## 目的

零成本验证配对实验的端到端流程，确保在运行真实（昂贵）实验之前，所有组件正确协作：
- 配置序列化和哈希
- AB/BA 顺序分配
- JSONL 结果保存和加载
- 批次完整性审计
- 三门槛统计计算

## 快速开始

```bash
# 运行 fake provider 验证脚本
PATH="$PWD/.venv/bin:$PATH" python benchmarks/test_fake_experiment.py

# 运行对应的测试
PATH="$PWD/.venv/bin:$PATH" pytest tests/test_fake_experiment.py -v
```

## 验证内容

### 1. 配置序列化（Config Serialization）
- **验证点**：`ExperimentConfig` 可以序列化为 JSON 并生成确定性哈希
- **预期**：同样的配置产生相同的哈希，不同配置产生不同哈希
- **输出示例**：`✓ Config serialization OK (hash: ad08bc32e18d0541)`

### 2. 顺序分配（Order Assignment）
- **验证点**：AB/BA 顺序分配是确定性的且平衡的
- **预期**：给定相同的 seed，10 个任务应该分配为 5 个 AB + 5 个 BA
- **输出示例**：`✓ Order assignment OK (AB=5, BA=5)`

### 3. JSONL 序列化（JSONL Serialization）
- **验证点**：`PairedRun` 可以保存为 JSONL 并正确加载
- **预期**：保存和加载后数据完整性保持不变
- **输出示例**：`✓ JSONL serialization OK (2 runs)`

### 4. 批次完整性审计（Batch Completeness Audit）
- **验证点**：`audit_batch_completeness` 可以检测缺失、额外和重复的运行
- **预期**：10 个计划任务，10 个实际收据，无缺失/额外/重复
- **输出示例**：`✓ Completeness audit OK: 10/10`

### 5. 风险差异置信区间（Risk Difference CI）
- **验证点**：`paired_risk_difference_ci` 计算配对风险差异和单侧 95% CI 下界
- **测试场景**：Automatic 80% vs Forced Full 90% → RD ≈ -10pp
- **预期**：RD 在 -15pp 到 -5pp 之间，CI 下界为负值
- **输出示例**：`✓ Risk difference CI OK: RD=-10.0pp [95% CI lower: -31.4pp]`

## 测试数据

脚本使用以下 fake 数据：

```python
# 10 个任务，8 个 Automatic 成功，9 个 Forced Full 成功
tasks = [
    # Automatic Pass, Forced Full Pass
    ("task-000", True, True),   # 同等好
    ("task-001", True, True),
    ("task-002", True, True),
    ("task-003", True, True),
    ("task-004", True, True),
    ("task-005", True, True),
    ("task-006", True, True),
    ("task-007", True, True),
    # Automatic Fail, Forced Full Pass (证明 Forced Full 更强)
    ("task-008", False, True),
    # Automatic Fail, Forced Full Fail (两者都失败)
    ("task-009", False, False),
]
```

## 文件位置

- **验证脚本**：`benchmarks/test_fake_experiment.py`
- **测试文件**：`tests/test_fake_experiment.py`
- **统计模块**：`benchmarks/paired_statistics.py`
- **实验运行器**：`benchmarks/run_paired_experiment.py`

## 下一步

Fake provider 验证通过后，即可准备运行真实实验：

1. **选择任务集**：使用密封的 v2 suite（simple 60 + medium 60）
2. **配置实验**：设置 provider、model、reasoning_effort
3. **运行实验**：`python benchmarks/run_paired_experiment.py ...`
4. **分析结果**：使用 `benchmarks/paired_statistics.py` 中的三门槛测试

## 成功标准

脚本最后输出：
```
============================================================
✓ All fake provider validations passed
============================================================
```

## 故障排查

如果验证失败：

1. **检查环境**：确保虚拟环境激活且所有依赖已安装
2. **检查测试**：运行 `pytest tests/test_paired_statistics.py -v` 确保统计模块正常
3. **检查导入**：确保 `benchmarks/` 在 Python 路径中
4. **检查数据**：验证 `RunRecord` 字段是否与最新的 `qqcode_benchmark.py` 一致

## 设计原则

1. **零成本**：不调用任何真实 LLM API
2. **快速**：整个验证在 2 秒内完成
3. **自包含**：可以独立运行，不依赖外部服务
4. **确定性**：相同输入产生相同输出（除了 bootstrap CI 的随机性，但有 seed 控制）
5. **全面**：覆盖端到端流程的所有关键组件
