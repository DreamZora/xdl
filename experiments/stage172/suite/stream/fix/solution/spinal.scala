import spinal.core._

class Trial(w: Int) extends Component {
  val clk, rst = in Bool()
  val a_valid, a_last = in Bool()
  val a_data = in UInt(w bits)
  val a_ready = out Bool()
  val b_valid, b_last = in Bool()
  val b_data = in UInt(w bits)
  val b_ready = out Bool()
  val out_ready = in Bool()
  val out_valid, out_last = out Bool()
  val out_data = out UInt(w bits)
  val out_b = out Bool()

  val sync = ClockDomain(clk, rst, config = ClockDomainConfig(resetKind = SYNC))
  val arb = new ClockingArea(sync) {
    val locked = Reg(Bool()) init False
    val turn_b = Reg(Bool()) init False
    val sel_b = Mux(locked, turn_b, b_valid && (!a_valid || turn_b))
    val present = Mux(sel_b, b_valid, a_valid)
    val tail = Mux(sel_b, b_last, a_last)
    out_valid := present
    out_last := present && tail
    out_data := Mux(present, Mux(sel_b, b_data, a_data), U(0, w bits))
    out_b := present && sel_b
    a_ready := present && !sel_b && out_ready
    b_ready := present && sel_b && out_ready

    // BEGIN control
    val finish = tail && out_ready
    locked := Mux(present, !finish, locked)
    when(present) { turn_b := Mux(finish, !sel_b, sel_b) }
    // END control
  }
}
