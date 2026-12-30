import spinal.core._

class Trial(w: Int, extra: Int, tagMsb: Boolean) extends Component {
  require(w > 0, "w must be positive")
  require(extra >= 0, "extra must be non-negative")

  val clk, rst, flush, en, valid = in Bool()
  val data = in UInt(w bits)
  val frame = out Bits(w + 1 bits)

  val sample = if (tagMsb) valid ## data.asBits else data.asBits ## valid
  val sync = ClockDomain(clk, rst || flush, config = ClockDomainConfig(resetKind = SYNC))
  val history = new ClockingArea(sync) {
    frame := (0 to extra).foldLeft(sample) { (prev, _) =>
      RegNextWhen(prev, en) init 0
    }
  }
}

object Generate {
  def main(args: Array[String]): Unit = {
    def emit(id: String, w: Int, extra: Int, tagMsb: Boolean): Unit = {
      SpinalConfig(targetDirectory = args(0), netlistFileName = s"$id.sv",
                   headerWithRepoHash = false)
        .generateSystemVerilog(new Trial(w, extra, tagMsb))
    }
    emit("base", 8, 0, tagMsb = true)
    emit("mix", 13, 2, tagMsb = false)
    emit("wide", 65, 1, tagMsb = true)
    emit("edge", 1, 0, tagMsb = false)
  }
}
