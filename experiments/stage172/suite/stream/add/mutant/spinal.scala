import spinal.core._

class Trial(w: Int) extends Component {
  require(w > 0)
  val clk, rst, vi = in Bool()
  val di = in UInt(w bits)
  val mirror, ra, rb = in Bool()
  val ri, va = out Bool()
  val da = out UInt(w bits)
  val vb = out Bool()
  val db = out UInt(w bits)

  val domain = ClockDomain(clk, rst, config = ClockDomainConfig(resetKind = SYNC))
  val stage = new ClockingArea(domain) {
    val held = Reg(UInt(w bits)) init 0
    // BEGIN slot
    val pa = Reg(Bool()) init False
    val pb = Reg(Bool()) init False
    val room = (!pa && !pb) || (ra && (!pb || rb))
    val take = room && vi
    pa := take || (pa && !ra)
    pb := (take && mirror) || (pb && !rb)
    vb := pb
    db := Mux(pb, held, U(0, w bits))
    // END slot
    when(take) { held := di }
    ri := room
    va := pa
    da := Mux(pa, held, U(0, w bits))
  }
}
