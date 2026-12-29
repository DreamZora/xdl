import circt.stage.ChiselStage
import java.nio.file.{Files, Path}

object Generate {
  def main(args: Array[String]): Unit =
    Files.writeString(Path.of(args(0), "Trial.fir"), ChiselStage.emitCHIRRTL(new Trial))
}
