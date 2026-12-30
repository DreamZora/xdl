import spinal.core._

class Trial(w: Int, monitor: Boolean) extends Component {
  val clk, rst, clear, valid, ready, bad = in Bool()
  val data = in Bits(w bits)
  val frame = out Bits(w + 1 bits)
  val taken, pulse = out Bool()
  val alarm = out Bits(w + 1 bits)

  val sync = ClockDomain(clk, rst, config = ClockDomainConfig(resetKind = SYNC))
  val status = new ClockingArea(sync) {
    // BEGIN status
    val seen = Reg(Bool()) init False
    val fire = valid && ready
    val hit = if (monitor) fire && bad else False
    seen := fire
    taken := seen
    pulse := hit
    if (monitor) {
      val pending = Reg(Bool()) init False
      val saved = Reg(Bits(w bits)) init 0
      when (hit && (!pending || clear)) {
        pending := True
        saved := data
      } elsewhen (clear) {
        pending := False
        saved := 0
      }
      alarm := pending ## saved
    } else {
      alarm := 0
    }
    // END status
  }
  frame := valid ## data
}
