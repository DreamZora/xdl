add_repositories("xdl-local ./repo", {rootdir = os.scriptdir()})
add_addons("xdl")

for _, format in ipairs({"sv", "verilog", "rtlil", "gates"}) do
    target("increment-" .. format)
        add_rules("@addon/xdl/build", {format = format})
        add_files("src/top.xdl", {top = true})
        add_files("src/lane.xdl")
        add_values("xdl.params", "N=5")
end
