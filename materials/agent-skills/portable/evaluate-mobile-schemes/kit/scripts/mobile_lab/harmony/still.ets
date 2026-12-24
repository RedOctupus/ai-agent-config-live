// Deliberately no timers, animations or background polling. The recorder must
// work on an idle screen before it is allowed to send the first business input.
@Entry
@Component
struct Station {
  @State docked: boolean = false
  build() {
    Column({ space: 24 }) {
      Text('静水码头').fontSize(24).fontColor(Color.White)
      Text(this.docked ? "B9 靠岸" : "A7 候船").fontSize(32).fontColor(Color.White)
      Row().width(132).height(28).backgroundColor(Color.White)
      Button(this.docked ? "返回候船" : "确认靠岸").onClick(() => this.docked = !this.docked)
    }.height('100%').width('100%').justifyContent(FlexAlign.Center)
      .backgroundColor(this.docked ? '#168164' : '#164693')
  }
}
