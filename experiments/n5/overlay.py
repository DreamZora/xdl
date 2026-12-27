"""Create local, temporary observability overlays for generated nv_small RTL."""
import re

NOTICE = "// Modified locally for XDL N5 observation or substitution. See upstream LICENSE.\n"
PARTS = {
    "bank": ("cbuf", "NV_NVDLA_cbuf"),
    "mask": ("csc", "NV_NVDLA_CSC_wl"),
    "dot": ("cmac", "NV_NVDLA_CMAC_CORE_mac"),
    "sum": ("cacc", "NV_NVDLA_CACC_CALC_int8"),
}


def one(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"ambiguous anchor {old}")
    return text.replace(old, new)


def driver(source):
    text = source.read_text()
    # Bound the idle data fill by the real element width. Save queue and
    # syncpoint values before their storage is released.
    text = one(text, "AXI_WIDTH / 32", "AXI_WIDTH / AXI_WDATA_TYLEN")
    text = one(text, "axi_aw_txn &awtxn", "axi_aw_txn awtxn")
    text = one(text, "syncpts.erase(it);", "int hit = it->first; syncpts.erase(it);")
    text = one(text, "return it->first;", "return hit;")
    text = one(text, "uint64_t ticks = 0;", 'uint64_t ticks = 0;\nextern "C" long long n5_tick(){ return ticks; }')
    pos = text.index("axi_dbb->eval();")
    # Capture responder-side requests at the point where the driver samples
    # them. The upstream model toggles ready inside eval(), before the edge.
    requests = ("aw_awvalid aw_awready aw_awid aw_awlen aw_awaddr w_wvalid w_wready "
                "w_wlast w_wstrb w_wdata ar_arvalid ar_arready ar_arid ar_arlen ar_araddr")
    responses = "r_rvalid r_rready r_rlast r_rid r_rdata b_bvalid b_bready b_bid"
    config = "csb2nvdla_valid csb2nvdla_ready csb2nvdla_write csb2nvdla_addr csb2nvdla_wdat dla_intr"
    req = ["nvdla_core2dbb_"+k for k in requests.split()] + config.split()
    resp = ["nvdla_core2dbb_"+k for k in responses.split()]
    def log(kind, keys):
        args = ", ".join("(unsigned long long)dla->"+k for k in keys)
        return f'printf("N5 {kind} %lu' + ' %llx'*len(keys) + f'\\n", ticks, {args});\n'
    return NOTICE + text[:pos] + log("Q", req) + "axi_dbb->eval();\n" + log("R", resp) + text[pos+len("axi_dbb->eval();"):]


def bus(port):
    return "{"+",".join(f"bank{i//2}_ram{i%2}_wr{port}_en_d0" for i in reversed(range(64)))+"}"


def probe(part):
    a, b = bus(0), bus(1)
    gate, fields = {
        "bank": ("cdma2buf_wr_en0 || cdma2buf_wr_en1 || sc2buf_dat_rd_en || sc2buf_wt_rd_en || "
                 "sc2buf_dat_rd_valid || sc2buf_wt_rd_valid",
                 f"cdma2buf_wr_en0 cdma2buf_wr_addr0 cdma2buf_wr_data0 {a} "
                 f"cdma2buf_wr_en1 cdma2buf_wr_addr1 cdma2buf_wr_data1 {b} "
                 "sc2buf_dat_rd_en sc2buf_dat_rd_addr sc2buf_dat_rd_valid sc2buf_dat_rd_data "
                 "sc2buf_wt_rd_en sc2buf_wt_rd_addr sc2buf_wt_rd_valid sc2buf_wt_rd_data"),
        "mask": ("wt_req_valid", "wt_req_ori_element wt_req_vld_bit wt_req_addr_out"),
        "dot": ("pp_pvld_d0 || mac_out_pvld",
                "dat_actv_data wt_actv_data dat_actv_nz wt_actv_nz dat_actv_pvld wt_actv_pvld "
                "sum_out pp_pvld_d0 mac_out_data mac_out_pvld"),
        "sum": ("in_valid || out_final_valid || out_partial_valid",
                "in_data in_op in_op_valid in_valid i_sum_pd_nxt in_sel "
                "out_partial_valid out_partial_data out_final_valid out_final_data"),
    }[part]
    fmt = " %x"*len(fields.split())
    values = ", ".join(fields.split())
    return ('\nimport "DPI-C" function longint n5_tick();\n'
            f'always @(posedge nvdla_core_clk) if ({gate})\n'
            f'  $display("N5 {part} %0d %m{fmt}", n5_tick(), {values});\n')


def substitute(part, text):
    if part == "bank":
        # One bank decoder per port. Retain the original RAMs and read paths.
        for bank in range(32):
            for side in range(2):
                args = []
                for half in range(2):
                    stem = f"bank{bank}_ram{half}_wr{side}_en_d0"
                    text, n = re.subn(rf"^wire {stem} = .*?;", f"wire {stem};", text, flags=re.M)
                    if n != 1:
                        raise ValueError(stem)
                    args.append(stem)
                pos = f"wire {args[1]};"
                text = one(text, pos, pos+f"""
N5Select decode_{bank}_{side}(.enable(cdma2buf_wr_en{side}), .addr(cdma2buf_wr_addr{side}),
    .bank(5'd{bank}), .even({args[0]}), .odd({args[1]}));""")
        return text
    if part == "mask":
        expr = "N5Mask mask8(.count(wt_req_ori_element), .lanes(wt_req_vld_bit));"
        text, n = re.subn(r"^assign wt_req_vld_bit = .*?;", expr, text, flags=re.M)
    elif part == "dot":
        # Preserve the generated unreset pipeline, clocks and control wiring.
        expr = """wire pp_pvld_d0;
N5Dot mac8(.data_in(dat_actv_data), .weights(wt_actv_data),
    .data_nonzero(dat_actv_nz), .weight_nonzero(wt_actv_nz),
    .data_valid(dat_actv_pvld), .weight_valid(wt_actv_pvld),
    .total(sum_out), .valid(pp_pvld_d0));"""
        text, n = re.subn(r"^assign sum_out = [^;]+;", expr, text, flags=re.M)
        text, m = re.subn(r"^wire pp_pvld_d0 = .*?;", "", text, flags=re.M)
        if m != 1:
            raise ValueError("missing valid")
    elif part == "sum":
        expr = """N5Sum add(.contribution(in_data), .partial(in_op),
    .include_partial(in_op_valid), .total(i_sum_pd_nxt));"""
        text, n = re.subn(r"^assign i_sum_pd_nxt\[34:0\] = .*?;", expr, text, flags=re.M)
    else:
        raise ValueError(part)
    if n != 1:
        raise ValueError(part)
    return text


def create(out, folder, replace=()):
    folder.mkdir(exist_ok=True)
    (folder/"nvdla.cpp").write_text(driver(out.parents[1]/"verif/verilator/nvdla.cpp"))
    for part, (subdir, module) in PARTS.items():
        path = out/"vmod/nvdla"/subdir/(module+".v")
        text = path.read_text()
        if part in replace:
            text = substitute(part, text)
        index = text.index("\nendmodule")
        (folder/path.name).write_text(NOTICE + text[:index] + probe(part) + text[index:])


def extend(out, folder):
    """Allow a second run with XDL on the storage and weight request paths."""
    cbuf = folder/"NV_NVDLA_cbuf.v"
    text = cbuf.read_text()
    for bank in range(32):
        for signal, prefix, suffix in (("data_rd0", "dat", "0"), ("data_rd1", "dat", "1"),
                                       ("wt_rd", "wt", "")):
            names = []
            for half in range(2):
                wire = f"bank{bank}_ram{half}_{signal}_en"
                text, n = re.subn(rf"^wire {wire} = .*?;", f"wire {wire};", text, flags=re.M)
                if n != 1:
                    raise ValueError(wire)
                names.append(wire)
            pos = f"wire {names[1]};"
            text = one(text, pos, pos+f"""
N5Select read_{signal}_{bank}(.enable(sc2buf_{prefix}_rd_en{suffix}),
    .addr(sc2buf_{prefix}_rd_addr{suffix}), .bank(5'd{bank}),
    .even({names[0]}), .odd({names[1]}));""")
    cbuf.write_text(text)
    wl = folder/"NV_NVDLA_CSC_wl.v"
    text = wl.read_text()
    start = text.index("assign {mon_wt_req_addr_inc,")
    end = text.index("//| eperl: generated_end", start)
    inst = """N5Cursor select_weight(.clk(nvdla_core_clk), .rst_n(nvdla_core_rstn),
    .load(addr_init), .start(wt_entry_st_w[13:0]), .base(data_bank), .span(weight_bank),
    .valid(wt_req_pipe_valid), .available(wt_byte_avl), .required(wt_req_bytes),
    .channel_end(wt_req_channel_end), .group_end(wt_req_group_end),
    .fetch(wt_req_valid), .address(wt_req_addr_out));
"""
    text, n = re.subn(r"^assign wt_req_valid = .*?;", "", text[:start]+inst+text[end:], flags=re.M)
    if n != 1:
        raise ValueError("unexpected weight request driver")
    wl.write_text(text)
    # Match only the two named memory cells. Do not substitute other SRAMs.
    for w, d, bits, module in ((64, 256, 8, "N5Bank"), (272, 16, 4, "N5Partial")):
        name = f"nv_ram_rws_{d}x{w}"
        (folder/(name+".v")).write_text(f"""module {name}(
    input clk, input [{bits-1}:0] ra, input re, output [{w-1}:0] dout,
    input [{bits-1}:0] wa, input we, input [{w-1}:0] di, input [31:0] pwrbus_ram_pd);
{module} storage(.clk(clk), .rst(1'b0), .ra(ra), .re(re), .dout(dout),
    .wa(wa), .we(we), .di(di));
endmodule
""")
