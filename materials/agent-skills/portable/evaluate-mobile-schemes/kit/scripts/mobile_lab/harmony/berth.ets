import { window } from '@kit.ArkUI'

@Entry
@Component
struct Index {
  @State tick:number = 0
  @State chosen:number = 0
  @State switched:boolean=false
  private token:number=-1
  aboutToAppear():void {
    this.token=setInterval(()=>{ this.tick+=1 },155)
    window.getLastWindow(this.getUIContext().getHostContext()).then((w:window.Window)=>{
      this.chosen=w.getWindowProperties().id
    })
  }
  aboutToDisappear():void {clearInterval(this.token)}
  build() {
    Column({space: 24}) {
      Text("泊位牌 W"+this.chosen+"  T"+this.tick).fontSize(24).fontColor(Color.White)
      Text(this.switched ? "B9 靠岸" : "A7 候船").fontSize(32).fontColor(Color.White)
      Row().width(132).height(28).backgroundColor(Color.White).translate({x:this.tick%8*10-35})
      Button(this.switched ? "返回候船" : "确认靠岸").onClick(() => this.switched = !this.switched)
    }.height('100%').width('100%').justifyContent(FlexAlign.Center)
      .backgroundColor(this.switched ? '#168164' : '#164693')
  }
}
