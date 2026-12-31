add_rules("mode.debug", "mode.release")

target("${TARGET_NAME}")
    add_rules("@addon/xumi/build")
    add_files("src/blink.xum")

    -- Keep the 50 MHz hardware clock, but simulate a full blink in six cycles.
    set_runargs("-P", "CLK_HZ=12", "--sim", "tests/blink.jsonl")
