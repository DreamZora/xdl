import spinal.core._

abstract class SingleClock extends Component {
  val clk, rst = in Bool()
  val sync = ClockDomain(clk, rst, config = ClockDomainConfig(resetKind = SYNC))
}

object Generate {
  def main(args: Array[String]): Unit = {
    def emit(id: String, make: => Component): Unit = {
      val config = SpinalConfig(targetDirectory = args(0), netlistFileName = s"$id.sv",
                                headerWithRepoHash = false)
      config.generateSystemVerilog {
        val dut = make
        dut.setDefinitionName("Trial")
        dut
      }
    }

    emit("fifo0", new ShiftFifo(8, 2, replace = false))
    emit("fifo1", new ShiftFifo(17, 3, replace = false))
    emit("fifo2", new ShiftFifo(17, 3, replace = true))
    emit("mac0", new Mac(5, 2, 1))
    emit("mac1", new Mac(9, 4, 2))
    emit("arb0", new Arbiter(2))
    emit("arb1", new Arbiter(5))
    emit("cdc", new ToggleBridge)
    emit("array0", new Matrix(4, 4))
    emit("array1", new Matrix(3, 5))
    emit("bus0", new Endpoints(32, 2))
    emit("bus1", new Endpoints(64, 3))
  }
}
