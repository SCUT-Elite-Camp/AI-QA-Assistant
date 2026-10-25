import { defineHandler } from 'nitro'
import { multiInstanceEnabled } from '../../../utils/sharedRuntime'
export default defineHandler(()=>({enabled:multiInstanceEnabled()}))
