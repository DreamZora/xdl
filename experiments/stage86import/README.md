# 86c 第三次试验　按已导入对象保留摘要

第二次试验只换参数，128、256、512 三档仍超过 10% 峰值线。第一次准备新的组合图时，按本轮实际已导入的对象身份一次性筛选旧表，先丢弃未选中的记录，然后才生成新摘要。若没有接线检查，也在发布前筛选一次。首次接线检查之前的编辑错误不会动旧表。较早在子树内查环可能导致后续兄弟少复用，但不允许误用旧路径或省略查环。

沿用前两次的五档宽图、无故障换叶和只改参数的三套峰值判据。原始记录不合并。另验 43 步、锁、完整 Rust 回归和第五阶段。各系统用未插桩程序对照原回复，用调试程序连续跑两次修改序列，检查失败后再改叶模块的真实构造，保留与首版的差异。若复测日常延迟，继续使用最初的双窗和相同停止线。试验不进入默认。

## 复测

沿用[首版环境](../stage86reuse/README.md#从仓库根复测)。`check` 不带参数只复算归档。实跑时另建原版和三份试验调试程序，记录两次连续序列的构造和查环，不能把调试程序用于性能比较。源码和受测程序不应修改。

```sh
rc=target/p83build/one/dist/kit/xdl
python3 -m experiments.stage86import.build target/imported
python3 -m experiments.stage86import.check --compiler "$rc" --work target/imported --out target/imported-check
python3 -m experiments.stage86import --compiler "$rc" --work target/imported --out target/imported-pairs
python3 -m experiments.stage86import --check target/imported-pairs
```
