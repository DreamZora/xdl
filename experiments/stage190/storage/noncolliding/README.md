# 190 · 双口同沿碰撞时读值无保证

2027-01-01，基线 `aa3ec104`。实现前登记公开题，单独验收，不替换异宽读旧题或冻结题。

[DS300 v3.9.8 第 12 页](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/数据手册/DS300_Eagle_Datasheet.pdf)
说明跨口同址一写一读时写入成功、读取结果未知。即使器件有同口读旧选项，也不能据此保证跨口读值。
[Yosys 0.52 例子](https://yosyshq.readthedocs.io/projects/yosys/en/v0.52/getting_started/example_synth.html#memory-blocks)
在另一系列上用额外电路保证读旧；[未定义碰撞模式](https://yosyshq.readthedocs.io/projects/yosys/en/latest/using_yosys/synthesis/memory.html#synchronous-sdp-with-undefined-collision-behavior)
与该保证不同。本题不改变源设计的读旧或读新语义，也不接受免检承诺。

## 在选择物理块之前证明

`behavior = "collision_undefined"` 仅用于独立读写端口。要求同域、同上升沿、对应整个写字的行地址。
只有证明下式不可能成立才能使用。未证明时可选用原来的等价实现；只有这种硬块时须拒绝。
证明不引入新的门或改变请求；复位、越界与停读保持仍由原有逻辑处理。

```text
实际发起的读 && 实际发起的写 && (读所在写字的行号 == 写行号)
```

- 等宽：读写使能互斥、行号恒不同，或使能内明确检查行号不同，均可使用。只比较不同信号名不算证明。
- 异宽：18→9 的读地址 0、1 均同写行 0 冲突。只比较选字位、错误位段或比较完整窄字地址的低几位必须拒绝。
- 写口已使能时，全零掩码、只更新另一半字的掩码都不能排除碰撞。检查同址时缺少读旧或读新保证的两种反例。
- 与能保证读旧的旧模式共存时，可能冲突的读旧电路应保留旧实现、剔除无保证候选；既有模式和旧包签名不变。

## 独立镜像和恢复

合成器件，非实际 EG4 数据。固定直连；正有效 RE 和负有效 WE 共用引脚 `re`，
逻辑写请求为 `!re`，无需额外反相器。写字 4×4，窄字 8×2，逐位掩码。
镜像前两字节按升序写行、低位在前打包 9、A、4、7，末字节位 0 启用该模式；预期 `a9 74 01`。
分别用 `read_old`、`read_new` 生成并直接从镜像恢复。不得靠报告中的初值或资源计数代替回放。

- 依次读地址 0～7，结果 1、2、2、2、0、1、3、1。
- 停读时向行 3 写入 8、掩码 A，输出保持 1；再读地址 7、6，应得 3、1。
  零掩码写全零后，行 3 仍为 D。不把保持值误认作指定碰撞行为。
- 将写使能改成 `re`，读旧和读新都必须在映射时拒绝，不能留下半包。还原后在同一输出路径重新生成。
  两个物理使能脚都须有时序检查，不能因接线相同丢掉一份。

## 复跑

在仓库根，每次交付选新目录：

```sh
d=experiments/stage190/storage/noncolliding
xumi device check "$d"
xumi implement "$d/split.xum" --device-data "$d" --image "DATA=$d/rows.hex" \
  --pins "$d/pins.json" --opt area-3 --out guarded-build
```

[映射和隔离输入回归](../../../../tests/fabric_storage.rs)：Actions 选 `validation=pir`。
[两套隔离交付](../../../through197/kits/README.md#互斥读写)：选 `validation=physical-kits`，
检查 `physical/features/noncolliding.json`。两种读法都要确认 RE、WE 分别计时。

## 首次实现复验

[Actions 53197271154](https://github.com/DreamZora/xumi/actions/runs/53197271154/job/164736060100)
在 `c2b4f7f7` 通过三项新增回归。读旧、读新各自拒绝可能同时有效的写法与全零掩码反例，
恢复后均读回 `a9 74 01`，两使能各有建立、保持检查，共 38 项。等宽分银行允许不同行并行，
同一工程有读旧保证的候选不会因另一个模式不保证读值而被淘汰；18→9 在加入同步复位后
仍能证明以写行号排除冲突的写法，误比较窄地址低 9 位或只写另一半字均被拒绝。
18→9 的本项检查只到映射；完整镜像回放使用上面的 4→2 直连器件。
