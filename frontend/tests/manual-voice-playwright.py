"""Isolated browser regression, no real microphone, external request or publication.
A test-only signal is delivered through the Web Audio capture interface.
STT/chat/TTS are stubbed; verifies the application's recording and request sequence.
"""
import os,re
from playwright.sync_api import sync_playwright,expect
ROOT='http://127.0.0.1:3000'
SCRIPT=r"""
(() => {
  // Keep the native AudioContext + graph, simulate the worklet microphone chunks.
  const NativeAudioContext=window.AudioContext;
  let ended=0;window.__voiceEnded=()=>ended;
  const NativeGetUserMedia=navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
  navigator.mediaDevices.getUserMedia=async (...args)=>{
    const stream=await NativeGetUserMedia(...args);
    for(const t of stream.getTracks()){
      const stop=t.stop.bind(t);t.stop=()=>{ended++;stop()}
    }
    return stream;
  };
  window.__testMicMode='auto';
  window.AudioContext=class extends NativeAudioContext {
    constructor(...args){super(...args)}
    get audioWorklet(){return {addModule:async()=>{}}}
  };
  window.AudioWorkletNode=function(context){
    const node=context.createGain(),port={onmessage:null};node.gain.value=0;node.port=port;
    let elapsed=0,stopped=false;
    const nativeDisconnect=node.disconnect.bind(node);
    const timer=setInterval(()=>{
      if(stopped)return;
      const mode=window.__testMicMode;
      const amp=(mode==='auto'&&elapsed<650||mode==='manual')?.025:0;
      const samples=new Float32Array(Math.round(context.sampleRate/10)).fill(amp);
      elapsed+=100;
      port.onmessage?.({data:samples});
    },100);
    node.disconnect=(...args)=>{stopped=true;clearInterval(timer);return nativeDisconnect(...args)};
    return node;
  };
  // No audible output; exercise the real client's TTS request and completion.
  window.Audio=function(){const el={src:'',playbackRate:1,onended:null,onerror:null,pause(){},play(){setTimeout(()=>el.onended?.(),20);return Promise.resolve()}};return el};
})();
"""
with sync_playwright() as pw:
 b=pw.chromium.launch(executable_path=os.environ.get('CHROME_BIN') or None,args=['--no-sandbox','--disable-dev-shm-usage','--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream'])
 for theme in ['pearl','ice','glass-graphite']:
  ctx=b.new_context(viewport={'width':1440,'height':900},permissions=['microphone'],reduced_motion='reduce')
  ctx.add_init_script(SCRIPT)
  sent=[]
  def guard(r):
   req=r.request
   if req.url==ROOT+'/api/voice/status':r.fulfill(json={'available':True,'tts':True,'stt':True,'speakers':['aidar'],'default_speaker':'aidar'});return
   if req.url==ROOT+'/api/voice/stt' and req.method=='POST':
    assert 'multipart/form-data' in req.headers['content-type'] and b'RIFF' in req.post_data_buffer
    sent.append('stt');r.fulfill(json={'text':'тестовая фраза'});return
   if req.url==ROOT+'/api/chat' and req.method=='POST':
    assert req.post_data_json['text']=='тестовая фраза' and req.post_data_json['voice_mode'] is True
    sent.append('chat');r.fulfill(json={'text':'Тестовый ответ','conversation_id':'synthetic','context':{}});return
   if req.url==ROOT+'/api/voice/tts' and req.method=='POST':
    sent.append('tts');r.fulfill(status=200,content_type='audio/wav',body=b'RIFF');return
   if req.url.startswith(ROOT+'/') and (req.method in ('GET','HEAD','OPTIONS') or req.url==ROOT+'/api/auth/login'):r.continue_()
   else:r.abort()
  ctx.route('**/*',guard);p=ctx.new_page()
  p.goto(ROOT,wait_until='domcontentloaded');p.locator('[autocomplete=username]').fill(os.environ['QA_USER']);p.locator('input[type=password]').first.fill(os.environ['QA_PASSWORD']);p.get_by_role('button',name='Войти',exact=True).click()
  rail=p.locator('.sidebar');expect(rail).to_be_visible(timeout=60000)
  rail.get_by_role('button',name='Ассистент',exact=True).click()
  p.locator('[data-glass-option="'+theme+'"]').filter(visible=True).first.click()
  mic=p.get_by_role('button',name='Говорить с ассистентом')
  expect(mic).to_be_enabled(timeout=30000)
  mic.click()
  expect(p.get_by_role('button',name='Остановить запись')).to_be_visible()
  expect(p.locator('.manual-voice-meter')).to_be_visible()
  expect(p.get_by_text('Тестовый ответ',exact=True).last).to_be_visible(timeout=20000)
  expect(mic).to_be_enabled(timeout=30000)
  assert sent==['stt','chat','tts'],sent
  assert p.evaluate('window.__voiceEnded()')>=1
  # The second click remains an explicit alternative to automatic silence.
  p.evaluate("window.__testMicMode='manual'");mic.click();stop=p.get_by_role('button',name='Остановить запись');expect(stop).to_be_visible()
  expect(p.locator('.manual-voice-meter i')).not_to_have_attribute('style',re.compile(r'scaleX\(0\)'))
  # Wait for sufficient microphone input rather than issuing an empty capture.
  p.wait_for_timeout(450)
  stop.click();expect(mic).to_be_enabled(timeout=30000);assert sent==['stt','chat','tts']*2,sent
  # Leaving the assistant stops recording without sending any captured audio.
  mic.click();expect(stop).to_be_visible();rail.get_by_role('button',name='Главная',exact=True).click()
  expect(p.locator('.store-grid')).to_be_visible(timeout=30000);assert sent==['stt','chat','tts']*2,sent
  assert p.evaluate('window.__voiceEnded()')>=3
  if theme=='glass-graphite':
   rail.get_by_role('button',name='Ассистент',exact=True).click();expect(mic).to_be_enabled(timeout=30000)
   p.evaluate("window.__testMicMode='empty'");mic.click()
   expect(p.get_by_text('Не слышу речи.',exact=False)).to_be_visible(timeout=20000)
   assert sent==['stt','chat','tts']*2
   p.evaluate("()=>{navigator.mediaDevices.getUserMedia=async()=>{throw new DOMException('Denied','NotAllowedError')};return true}")
   mic.click()
   expect(p.get_by_text('Нет доступа к микрофону.',exact=False)).to_be_visible(timeout=10000)
   assert sent==['stt','chat','tts']*2
  print('PASS manual voice',theme,flush=True)
  ctx.close()
 b.close()
