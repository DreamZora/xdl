import spinal.core._

class Trial(w: Int, cross: Boolean) extends Component {
  val clk, rst, push, pick_b, admin = in Bool()
  val cmd_a, cmd_b = in UInt(w bits)
  val take_a, take_b = in Bool()
  val ready, valid_a, valid_b, denied = out Bool()
  val payload = out UInt(w bits)

  val sync = ClockDomain(clk, rst, config = ClockDomainConfig(resetKind = SYNC))
  val queue = new ClockingArea(sync) {
    val va = Reg(Bool()) init False
    val vb = Reg(Bool()) init False
    val fault = Reg(Bool()) init False
    // BEGIN storage
    val qa = Reg(UInt(w bits)) init 0
    val qb = Reg(UInt(w bits)) init 0
    // END storage

    val toB = if (cross) !pick_b else pick_b
    val room = (!va || take_a) && (!vb || take_b)
    val loadA = room && push && !toB
    val loadB = room && push && toB && admin
    when(room) {
      va := loadA
      vb := loadB
    }
    fault := room && push && toB && !admin
    ready := room
    valid_a := va
    valid_b := vb
    denied := fault

    // BEGIN route
    val dataA = if (cross) cmd_b else cmd_a
    val dataB = if (cross) cmd_a else cmd_b
    when(loadA) { qa := dataA }
    when(loadB) { qb := dataB }
    payload := Mux(va, qa, Mux(vb, qb, U(0, w bits)))
    // END route
  }
}
