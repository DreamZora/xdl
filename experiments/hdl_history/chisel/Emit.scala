import circt.stage.ChiselStage
import java.nio.file.{Files, Path}

object Emit {
  def main(args: Array[String]): Unit = {
    def emit(id: String, design: => Trial): Unit =
      Files.writeString(Path.of(args(0), id + ".fir"), ChiselStage.emitCHIRRTL(design))

    emit("base", new Trial(8, 0, tagMsb = true))
    emit("mix", new Trial(13, 2, tagMsb = false))
    emit("wide", new Trial(65, 1, tagMsb = true))
    emit("edge", new Trial(1, 0, tagMsb = false))
  }
}
