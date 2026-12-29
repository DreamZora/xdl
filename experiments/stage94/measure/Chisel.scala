object Bench {
  def main(args: Array[String]): Unit = {
    scala.io.Source.stdin.getLines().foreach { request =>
      val Array(w, s, l) = request.split(" ").map(_.toInt)
      val ir = ChiselStage.emitCHIRRTL(new Mac(w, s, l))
      Files.writeString(Path.of("mac.fir"), ir)
      println("READY")
    }
  }
}
