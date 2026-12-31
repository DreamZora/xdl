add_repositories("xumi-local ./repo", {rootdir = os.scriptdir()})
add_addons("xumi")

for _, format in ipairs({"sv", "verilog", "rtlil", "gates"}) do
    target("increment-" .. format)
        add_rules("@addon/xumi/build", {format = format})
        add_files("src/top.xum", {top = true})
        add_files("src/lane.xum")
        add_values("xumi.params", "N=5")
end
