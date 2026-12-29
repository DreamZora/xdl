import scala.io.Source
import scala.util.Using
import spinal.core._
import spinal.core.sim._

object Replay {
  def design(key: String): Component = key match {
    case "fifo0"  => new ShiftFifo(8, 2, replace = false)
    case "fifo1"  => new ShiftFifo(17, 3, replace = false)
    case "fifo2"  => new ShiftFifo(17, 3, replace = true)
    case "mac0"   => new Mac(5, 2, 1)
    case "mac1"   => new Mac(9, 4, 2)
    case "arb0"   => new Arbiter(2)
    case "arb1"   => new Arbiter(5)
    case "cdc"    => new ToggleBridge
    case "array0" => new Matrix(4, 4)
    case "array1" => new Matrix(3, 5)
    case "bus0"   => new Endpoints(32, 2)
    case "bus1"   => new Endpoints(64, 3)
  }

  def main(args: Array[String]): Unit = args.foreach { key =>
    // Compiling the component directly asks SpinalSim to expose an unused default domain.
    val report = SpinalConfig(targetDirectory = "rtl", netlistFileName = s"$key.sv",
                              headerWithRepoHash = false).generateSystemVerilog {
      val dut = design(key)
      dut.setDefinitionName("Trial")
      dut
    }
    val compiled = SimConfig.withIVerilog.workspaceName(key).compile(report)
    var pre, post = 0
    compiled.doSim(key, 94) { dut =>
      val io = dut.getAllIo.map(pin => pin.getName() -> pin).toMap
      Using.resource(Source.fromFile(s"$key.txt")) { file =>
        val rows = file.getLines()
        def pins(input: Boolean) = rows.next().split(" ").map { field =>
          val Array(name, width) = field.split(":")
          val pin = io(name)
          require(if (input) pin.isInput else pin.isOutput, s"$key direction: $name")
          require(pin.getBitsWidth == width.toInt, s"$key width: $field")
          pin
        }
        val inputs = pins(input = true)
        val outputs = pins(input = false)
        require(io.size == inputs.length + outputs.length, s"$key unexpected ports: ${io.keySet}")
        val (clocks, controls) = inputs.indices.partition(i => inputs(i).getName().startsWith("clk"))
        clocks.foreach(i => inputs(i).assignBigInt(0))
        if (key == "cdc") io("rst_n").assignBigInt(1)
        sleep(1)
        for ((row, step) <- rows.zipWithIndex) {
          val data = row.split(" ").map(BigInt(_))
          val after = data.length - outputs.length
          def check(phase: String, offset: Int): Unit = {
            for ((pin, i) <- outputs.zipWithIndex) {
              val actual = pin.toBigInt
              val expected = data(offset + i)
              assert(actual == expected,
                s"$key step=$step $phase.${pin.getName()} expected=$expected actual=$actual")
            }
          }
          controls.foreach(i => inputs(i).assignBigInt(data(i)))
          sleep(2)
          if (after > inputs.length) {
            check("pre", inputs.length)
            pre += 1
          }
          // Commit all clock changes in one simulation delta, including coincident edges.
          clocks.foreach(i => inputs(i).assignBigInt(data(i)))
          if (clocks.nonEmpty) sleep(2)
          check("post", after)
          post += 1
          clocks.foreach(i => inputs(i).assignBigInt(0))
          sleep(1)
        }
      }
    }
    println(s"PASS $key pre=$pre post=$post")
  }
}
