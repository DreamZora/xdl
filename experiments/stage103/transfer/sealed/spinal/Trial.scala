import spinal.core._

class Trial extends Component {
  val clk, rst, en, home = in Bool()
  val ab = in UInt(2 bits)
  val pos_q = out UInt(4 bits)
  val tick = out Bool()

  val sync = ClockDomain(clk, rst, config = ClockDomainConfig(resetKind = SYNC))
  val state = new ClockingArea(sync) {
    val prev = Reg(UInt(2 bits)) init 0
    val count = Reg(UInt(4 bits)) init 0
    val pulse = Reg(Bool()) init False
    val moved = en && ab =/= prev
    when(home || en) { prev := ab }
    when(home) { count := 0 }
      .elsewhen(moved) { count := count + 1 }
    pulse := !home && moved
    pos_q := count
    tick := pulse
  }
}
