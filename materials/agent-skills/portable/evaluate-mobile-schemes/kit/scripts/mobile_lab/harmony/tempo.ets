// Calibration only. Count requested states, not screen refreshes.
@Entry
@Component
struct Tempo {
  @State value:number=0
  @State elapsed:number=0
  @State lane:number=AppStorage.get<number>('chosen') ?? 0
  private start:number=0
  private handle:number=-1

  advance():void {
    this.value += 1
    if (this.value > 36) {
      this.elapsed = Date.now()-this.start
      return
    }
    this.handle=setTimeout(()=>{ this.advance() },this.value<=12 ? 250 : (this.value<=24 ? 100 : 50))
  }

  aboutToDisappear():void { clearTimeout(this.handle) }

  build() {
    Column({space:18}) {
      Text(this.lane===1 ? 'A  蓝湾' : 'B  青松').fontSize(38).fontColor(Color.White)
      Text('状态 ' + this.value).fontSize(38).fontColor(Color.White)
      Row(){
        ForEach([1,2,4,8,16,32],(bit:number)=>{
          Row().width('16%').height(80).backgroundColor((this.value & bit) === 0 ? '#080808' : '#F7F7F7')
        })
      }.width('100%').justifyContent(FlexAlign.Center)
      Button('开始计时').onClick(()=>{
        if(this.value===0){this.start=Date.now();this.advance()}
      })
      Text('用时 ' + this.elapsed + ' ms').fontSize(23).fontColor(Color.White)
    }.height('100%').width('100%').justifyContent(FlexAlign.Center).backgroundColor(this.lane===1 ? '#164693' : '#168164')
  }
}
