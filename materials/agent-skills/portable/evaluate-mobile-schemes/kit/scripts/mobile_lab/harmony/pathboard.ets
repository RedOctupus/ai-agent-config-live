import { hilog } from '@kit.PerformanceAnalysisKit'
@Entry
@Component
struct PathBoard {
  @State tile: string = 'A'
  @State zoom: number = 100
  @State leg: number = 0
  @State hold: number = -1
  private t0: number = 0
  private x0: number = 0
  private y0: number = 0
  private baseline:number=100
  private initial: number = 0
  private multi: boolean = false
  private xs: Map<number,number> = new Map<number,number>()
  near(x:number,y:number,a:number,b:number):boolean {
    return Math.abs(x-a)<=5 && Math.abs(y-b)<=5
  }
  event(e: TouchEvent):void {
    const k = e.type===TouchType.Down?'D':e.type===TouchType.Move?'M':e.type===TouchType.Up?'U':'C'
    const t = Math.floor(e.timestamp/1000000)
    const points = e.changedTouches
    for(let i=0;i<points.length;i++){
      const p = points[i]
      const x = Math.round(this.getUIContext().vp2px(p.displayX)*100/1256)
      const y = Math.round(this.getUIContext().vp2px(p.displayY)*100/2760)
      const id=p.id
      hilog.info(0x0000,'GProbe','GP!%{public}s', [t,k,id,x,y].join(','))
      if(k==='C'){this.xs.clear();return}
      if(k==='D' && this.xs.size===0){
        this.t0=t;this.x0=x;this.y0=y;this.leg=0;this.hold=-1;this.multi=false
      }
      this.xs.set(id,x)
      if(this.xs.size===2){
        const a=Array.from(this.xs.values())
        const d=Math.abs(a[1]-a[0])
        if(!this.multi){this.initial=d;this.baseline=this.zoom;this.multi=true}
        if(k==='M' && this.initial>0)this.zoom=Math.round(this.baseline*d/this.initial)
      }
      if(k==='M' && !this.multi){
        if(this.hold<0 && (this.x0!==x||this.y0!==y))this.hold=t-this.t0
        if(this.leg===0 && this.near(x,y,80,62))this.leg=1
        if(this.leg===1 && this.near(x,y,20,62))this.leg=2
      }
      if(k==='U'){
        this.xs.delete(id)
        if(!this.multi && this.tile==='A' && this.near(this.x0,this.y0,20,36) && this.near(x,y,80,36) && this.hold>=500)this.tile='B'
        if(!this.multi && this.tile==='B' && this.near(this.x0,this.y0,80,36) && this.near(x,y,20,36) && this.leg===2)this.tile='A'
        if(this.xs.size===0)hilog.info(0x0000,'GProbe','STATE!%{public}s',[this.tile,this.zoom,this.hold,this.leg].join(','))
      }
    }
    this.draw()
  }
  private ctx:CanvasRenderingContext2D=new CanvasRenderingContext2D(new RenderingContextSettings(true))
  draw():void {
    const w=this.ctx.width
    const h=this.ctx.height
    if(w<1 || h<1)return
    this.ctx.fillStyle='#112E46'
    this.ctx.fillRect(0,0,w,h)
    this.ctx.font='22vp sans-serif'
    this.ctx.fillStyle='#80ECD1'
    this.ctx.fillText('手势校准    '+this.tile+'    '+this.zoom+'%',0.09*w,0.14*h)
    this.ctx.fillStyle='#FFFFFF'
    this.ctx.font='18vp sans-serif'
    this.ctx.fillText('A',w*0.19,h*0.31)
    this.ctx.fillText('B',w*0.79,h*0.31)
    this.ctx.fillText('①',w*0.78,h*0.64)
    this.ctx.fillText('②',w*0.18,h*0.64)
    this.ctx.fillText('移动前 '+this.hold+' ms    路标 '+this.leg+' / 2',0.08*w,0.83*h)
    this.ctx.fillStyle='#FCBF51'
    this.ctx.beginPath()
    this.ctx.arc(w*(this.tile==='A'?0.2:0.8),0.35*h,15,0,Math.PI*2)
    this.ctx.fill()
    this.ctx.fillStyle='#80ECD1'
    this.ctx.beginPath()
    this.ctx.arc(w*0.5,h*0.515,this.zoom*0.2,0,Math.PI*2)
    this.ctx.fill()
  }
  build(){
    Canvas(this.ctx).width('100%').height('100%').id('PathBoard')
      .onReady(()=>{this.draw()})
      .onTouch((e:TouchEvent)=>{this.event(e)})
  }
}
