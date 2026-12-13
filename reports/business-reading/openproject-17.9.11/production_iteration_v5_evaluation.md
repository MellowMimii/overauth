# OpenProject V5 存档问答重评

旧脚本给所有回答统一写入了完整标签。原满分结论已撤回，旧输出保存在 superseded 目录。
下表仅统计独立会话的逐题评审记录。每次统计都检查问题、材料、答案、判分口径和引用来源是否匹配。
GLM-5.3 在独立会话中盲评，模型原判保存在 blind_metrics。下表包含后续助手复核的改判，复核时可见组别。

| 原输入条件 | 轮次 | 完整 | 部分 | 遗漏 | 相反 |
|---|---|---:|---:|---:|---:|
| 原图谱（含引文） | run_1 | 18 | 0 | 0 | 0 |
| 原图谱（含引文） | run_2 | 18 | 0 | 0 | 0 |
| 原图谱（含引文） | run_3 | 18 | 0 | 0 | 0 |
| 原图谱加相邻原文 | run_1 | 17 | 1 | 0 | 0 |
| 原图谱加相邻原文 | run_2 | 17 | 1 | 0 | 0 |
| 原图谱加相邻原文 | run_3 | 18 | 0 | 0 | 0 |

## 复核改判

- production_graph_plus_sources/run_1/P01 由完整改为部分。先说父项与子项合计，又把父子 Work 是否合并求和说成未说明。P146 已给出合计范围，回答对关键结论保留了疑义。
- production_graph_plus_sources/run_2/P04 由完整改为部分。回答给出了公式和不可编辑条件。P133 和 P137 可证自动计算，不能手动修改需 P131 的明确说明，回答未引。

这 108 份回答重复使用 18 道固定题目。两组都带有原文引文。

[逐题重评](production_iteration_v5_reviews.json) · [原始回答](production_iteration_v5_results.json) · [评审调用记录](../manual-comparison/v5_blind_reviews.json) · [新对照](../manual-comparison/README.md)
