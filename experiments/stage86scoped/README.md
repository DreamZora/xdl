# 86c 第二次试验　提前释放失效的依赖摘要

[首版宽图](../stage86reuse/fanout.py)在切换叶源码时同时保留两份摘要，512 路高水位从 49,616 KiB 增至 83,232 KiB。第二次试验从相同的 RC2 另起源码副本，不叠加首版补丁。复用表放在 Project，会话外仍可持有 Build，不再一起保留该表。先按来源、镜像与传递依赖释放确定失效的记录，剩余记录只在生成预算通过、导入完成并核实为同一个定义对象后才移入当前表。失败时放弃临时表，可保留上一次成功的硬件快照。允许下次重新计算，不能跳过检查。

继续用[相同五档](../stage86reuse/README.md#另查大扇入扇出的生命周期)和 10% 峰值线。每一步完整回复均须与首版和原版相同。另查两个系统的摘要实际构造和顶层查环，复跑 [43 步独立回归](../stage86edges/)和原锁。计时若执行仍按[原双窗预登记](../stage86reuse/README.md)，单列原始数据，不与首版拼接。一个反例得到改进不能证明所有形状都满足内存界限。

## 追加反例

原宽图在换叶之前有一次故障，可能提前释放缓存。追加两个无错误序列。先删除故障与撤销，保持其余输入不变。再把叶定义参数化，用同一份叶源码，改变父级的实参，然后切回。所有数据、端口与组合依赖保持不变。两组各自从空进程开始，仍测五档、三顺序和同一峰值线。另在接连两次系统修改序列中检查故障后的第一笔有效编辑会不会失去复用。前一项结果不覆盖这两种情况。

## 复测

沿用[首版环境](../stage86reuse/README.md#从仓库根复测)。不带参数的两项功能核验只读取归档。新测量的入口如下，目录均应不存在。

```sh
rc=target/p83build/one/dist/kit/xdl
python3 -m experiments.stage86scoped.build target/scoped
python3 -m experiments.stage86scoped.check --compiler "$rc" --work target/scoped --out target/scoped-check
python3 -m experiments.stage86scoped.continuous --compiler "$rc" \
  --trial target/scoped/target/x86_64-unknown-linux-gnu/release/xdl --out target/scoped-more.json.gz
python3 -m experiments.stage86scoped --compiler "$rc" --work target/scoped --out target/scoped-pairs
python3 -m experiments.stage86scoped --check target/scoped-pairs
```
