import chisel3._
import circt.stage.ChiselStage
import java.nio.file.{Files, Path}

abstract class Trial extends RawModule {
  override def desiredName: String = "Trial"
}

abstract class ClockedTrial extends Trial {
  val clk = IO(Input(Clock()))
  val rst = IO(Input(Bool()))
}

object Emit {
  def main(args: Array[String]): Unit = {
    def emit(id: String, design: => Trial): Unit = {
      Files.writeString(Path.of(args(0), id + ".fir"), ChiselStage.emitCHIRRTL(design))
    }

    emit("fifo0", new ShiftFifo(8, 2, replace = false))
    emit("fifo1", new ShiftFifo(17, 3, replace = false))
    emit("fifo2", new ShiftFifo(17, 3, replace = true))
    emit("mac0", new Mac(5, 2, 1))
    emit("mac1", new Mac(9, 4, 2))
    emit("arb0", new Arb(2))
    emit("arb1", new Arb(5))
    emit("cdc", new EventBridge)
    emit("array0", new Matrix(4, 4))
    emit("array1", new Matrix(3, 5))
    emit("bus0", new Bus(32, 2))
    emit("bus1", new Bus(64, 3))
  }
}
