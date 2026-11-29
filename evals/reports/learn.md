# Learn 前后对比（模拟用户）

候选池 169 套；每个模拟用户 5 个随机种子取平均；第 2、3 轮只在没展示过的房源上排序。

| 模拟用户 | 方法 | 第 1 轮 NDCG@10 | 第 2 轮 | 第 3 轮 | 第 3 轮 P@5 |
|---|---|---|---|---|---|
| commuter | none | 0.959 | 0.952 | 0.95 | 1.0 |
| commuter | threshold | 0.959 | 0.952 | 0.95 | 1.0 |
| commuter | learner | 0.959 | 0.977 | 0.971 | 1.0 |
| new_building_fan | none | 0.845 | 0.699 | 0.625 | 0.2 |
| new_building_fan | threshold | 0.845 | 0.699 | 0.625 | 0.2 |
| new_building_fan | learner | 0.845 | 0.827 | 0.951 | 1.0 |
| budget_first | none | 0.688 | 0.72 | 0.653 | 0.4 |
| budget_first | threshold | 0.688 | 0.72 | 0.653 | 0.4 |
| budget_first | learner | 0.688 | 0.841 | 0.85 | 0.84 |
| pet_owner_no_geylang | none | 0.998 | 0.997 | 0.993 | 1.0 |
| pet_owner_no_geylang | threshold | 0.998 | 0.997 | 0.993 | 1.0 |
| pet_owner_no_geylang | learner | 0.998 | 0.993 | 0.998 | 1.0 |
| space_lover | none | 0.781 | 0.797 | 0.917 | 0.8 |
| space_lover | threshold | 0.781 | 0.797 | 0.917 | 0.8 |
| space_lover | learner | 0.781 | 0.859 | 0.91 | 0.6 |

学习器在第 2 轮同时胜过两个对照的用户数：4/5
