import scope from 'libscope.so'

@Entry
@Component
struct Index {
  @StorageProp('chosen') chosen: number = 0
  @StorageProp('port') port: number = 0
  @State code: string = ''

  aboutToAppear(): void {
    this.code = scope.start(this.chosen, this.port)
  }

  build() {
    Column({ space: 24 }) {
      Text('窗口核验').fontSize(30).fontColor(Color.White)
      Text('仅窗口 ' + this.chosen).fontSize(21).fontColor(Color.White)
      Text('仅视频 · 无音轨').fontSize(18).fontColor(Color.White)
      if (this.code.length > 0) {
        Text('本机配对 ' + this.code).fontSize(13).fontColor(Color.White)
      } else {
        Text('未绑定窗口').fontSize(16).fontColor(Color.White)
      }
    }.height('100%').width('100%').justifyContent(FlexAlign.Center).backgroundColor('#A11646')
  }
}
