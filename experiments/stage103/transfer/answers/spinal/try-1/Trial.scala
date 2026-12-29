import spinal.core._

class Trial extends Component {
  val clk, rst, en, home = in Bool()
  val ab = in UInt(2 bits)
  val pos_q = out UInt(4 bits)
  val tick, fault = out Bool()

  val sync = ClockDomain(clk, rst, config = ClockDomainConfig(resetKind = SYNC))
  val state = new ClockingArea(sync) {
    val prev = Reg(UInt(2 bits)) init 0
    val count = Reg(UInt(4 bits)) init 0
    val pulse = Reg(Bool()) init False
    val error = Reg(Bool()) init False
    val changedA = prev(1) ^ ab(1)
    val changedB = prev(0) ^ ab(0)
    val moved = en && (changedA ^ changedB)
    val forward = prev(1) ^ ab(0)
    when(home || en) { prev := ab }
    when(home) { count := 0 }
      .elsewhen(moved) {
        when(forward) { count := count + 1 }
          .otherwise { count := count - 1 }
      }
    pulse := !home && moved
    error := !home && en && changedA && changedB
    pos_q := count
    tick := pulse
    fault := error
  }
}
