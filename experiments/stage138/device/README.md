# 两个写者和字节读取：HX8K 的端口选择

[并行](parallel.toml)和[仲裁](arbitrate.toml)只改变一项策略。两路 16 位输入分别按两位掩码修补同一张 256 行记录表，两路独立的 8 位读者按 9 位字节地址取样。写地址和读地址独立。

## 预先确定的判据

1. 对两版送同一批请求。每拍用一张 512 字节表先读再写，停读保持上次字节。上电先写满，不从器件初值推断语言的未初始化位。复位清读结果、保留表并禁止新写。独立核对沿前和沿后输出及授权。
2. 同址字节掩码相交才算冲突。并行版拒绝整对相交写，调用方先重发 A 再重发 B；轮转版只重发未获准的一笔。重发沿不重复读。独立统计授权、同时写入、冲突、重试拍、读停顿和总拍数。
3. 在相同 HX8K-CT256 引脚、25 MHz、种子 41 下比较两版。字级 RTLIL 映射后、布局布线后与位流反解后逐拍回放，不以工具退出码、单元统计或最后读值代替。
4. 核对每个实际 RAM 的模式、位置、读使能、字地址以及落地的写使能、地址、数据和低有效掩码。每次合法授权在下一沿写入两份副本，复位沿也要保留上拍已接受的写。任一重复写、漏写、错位或读取旧值不符都算失败。

## 先用十一拍定位接线问题

以下命令从仓库根运行，`xdl` 为本次构建。需要 Yosys 0.52、相邻的 yosys-abc 和 Icarus 12.0，`XDL_ICE_ROOT` 指向含 `share/yosys/ice40/cells_sim.v` 的安装前缀。

```sh
d=experiments/stage138/device
out=$(mktemp -d)
xdl=target/release/xdl
"$xdl" memory generate "$d/parallel.toml" --out "$out/parallel"
src="$out/parallel/capture.xdl"
"$xdl" "$src" --events "$d/capture.jsonl"
"$xdl" mapping "$src" --require ram --target "$d/hx8k.toml" \
  --yosys "$(command -v yosys)" --abc "$(command -v yosys-abc)" \
  --replay "$d/capture.json" --vectors "$d/capture.jsonl" \
  --model-root "$XDL_ICE_ROOT/share/yosys/ice40" \
  --iverilog "$(command -v iverilog)" --vvp "$(command -v vvp)" --out "$out/map"
```

[事件](capture.jsonl)第 2 拍写入第 0 和第 255 行。第 3 拍两个口分别读这两行的低字节，结果为 `0xCD34`；同时两个写者按互补掩码将第 0 行改成 `0x56BA`。第 4 拍交换读取的字节顺序，结果为 `0xBA56`，两个写者争用低字节，授权为零。第 5、6 拍分别重发。随后两拍交替停读和更新，复位后读回末次写入的 `0x44`。最后一拍返回 `0x56CD`。

[映射配置](hx8k.toml)要求每个声明按 `bank_suffix = ".0.0"` 找到自己的硬 RAM。[回放合同](capture.json)绑定该综合版本的单元数和原始模型，另外核对每个块的读写时钟、行号最低位和最高位直连。行号不含字节地址的最低位。首个时钟低电平只作启动，检查余下 21 个事件。
