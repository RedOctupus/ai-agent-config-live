import { UIAbility, Want } from '@kit.AbilityKit'
import { window } from '@kit.ArkUI'
export default class EntryAbility extends UIAbility {
  onCreate(want: Want): void {
    AppStorage.setOrCreate<number>('chosen', Number(want.parameters?.['window'] ?? 0))
    AppStorage.setOrCreate<number>('port', Number(want.parameters?.['port'] ?? 0))
  }
  onWindowStageCreate(stage: window.WindowStage): void {
    stage.loadContent('pages/Index')
  }
}
