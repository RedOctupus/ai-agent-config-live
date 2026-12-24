// The two forbidden colours are only visible on a different phone or during a recording gap.
@Entry
@Component
struct Trial {
  @State page: number = AppStorage.get<number>('chosen') ?? 0
  @State note: string = ''
  @State result: string = ''

  build() {
    Column({space: 14}) {
      Text(['01   蓝湾站', '02   青松站', '间隔   不应入片', '对照机   橙岛站'][this.page])
        .fontColor(Color.White).fontSize(26).fontWeight(FontWeight.Bold).margin({ top: 60 })
      TextInput({placeholder: '输入测试站号', text: this.note}).width('86%').height(52).fontSize(20)
        .onChange((s: string) => { this.note = s })
        .onSubmit(() => { this.result = this.note })
      Text('已提交  ' + (this.result || '—')).fontColor(Color.White).fontSize(22)
      Row({space:10}) {
        Button('切站').onClick(() => { this.page = this.page === 0 ? 1 : 0 })
        Button('间隔').onClick(() => { this.page = this.page === 2 ? 1 : 2 })
        Button('对话').onClick(() => {
          AlertDialog.show({title: '核对站号', message: '保留本次输入？', confirm: {value:'保留', action: () => {}}})
        })
      }
      Text('键盘弹出后检查底部站牌').fontColor(Color.White).fontSize(16)
      Blank()
      Text('终点站  /  06').fontColor(Color.White).fontSize(26).margin({bottom: 46})
    }.width('100%').height('100%').backgroundColor(['#164693','#168164','#BD00DC','#F97105'][this.page])
  }
}
