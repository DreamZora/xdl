"""Trace each device through to the CSR, including unexercised input bits."""
from ..mcu import wiring


def check(profile, mapping, ir):
    endpoints = {"msip": "soft.msip", "mtip": "timebase.mtip", "meip": "controller.meip"}
    path = "Mcu"
    for child in ("soc", "core", "cpu", "csr"):
        parent = mapping["definitions"][mapping["paths"][path]]
        pins = parent["instances"][child]["pins"]
        for name, source in endpoints.items():
            wiring._references(mapping, f"{child}.{name}", pins[name],
                               [source if path == "Mcu" else name], path)
        path += "." + child
    pin = mapping["definitions"]["Mcu"]["instances"]["controller"]["pins"]["sources"]
    wiring._references(mapping, "controller.sources", pin, ["bind_controller_sources"])
    high = ("cat", "i2c.i2c_irq", "spi.spi_irq")
    low = ("cat", ("bit_at", 0, 1, "gpio_in"), "uart.uart_irq")
    bits = ("cat", ("slice", 0, 28, ("&", "gpio_in", 0)), ("cat", high, low))
    return wiring.decode(profile, ir, extra_slots=("controller", "timebase", "soft"),
                         bindings={"bind_controller_sources": bits})
