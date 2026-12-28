" 只在受管会话安装桥接。每次操作在本地重新检查，拒绝任意命令、映射与控制序列。
if !has('channel') || !exists('*json_decode') || empty($AB_TERMINAL_SOCKET) || exists('g:ab_connected')
  finish
endif
let g:ab_connected = 1
let s:retry = 1
function! s:closed(channel) abort
  if s:retry && has('timers') && a:channel is s:ab
    let s:retry = 0
    call timer_start(50, { -> s:connect() })
  endif
endfunction

function! s:handle(channel, request) abort
  if a:channel isnot s:ab || ch_status(a:channel) !=# 'open' || strlen(a:request) > 8192
    return
  endif
  let req = json_decode(a:request)
  let m = mode(1)
  let state = {'mode': m ==# 'n' ? 'normal' : m ==# 'i' ? 'insert' : 'unknown', 'modified': &modified ? v:true : v:false}
  let result = {'id': req.id, 'epoch': req.epoch, 'ok': v:false}
  if req.method ==# 'state.get'
    let result.state = filter(state, {k, v -> index(req.fields,k) >= 0})
    let result.ok = v:true
    let s:retry = 1
  elseif index(['n','i'],m) >= 0 && empty(filter(copy(req.require), {k,v -> !has_key(state,k) || state[k] isnot# v}))
    if req.method ==# 'input.key' && m ==# 'n' && index(['h','j','k','l','i'],req.key) >= 0
      call feedkeys(req.key, 'in')
      let result.ok = v:true
    elseif req.method ==# 'input.key' && m ==# 'i' && req.key ==# 'Escape'
      call feedkeys("\<Esc>", 'in')
      let result.ok = v:true
    elseif req.method ==# 'input.text' && m ==# 'i' && req.text !~# '[[:cntrl:]]'
      call feedkeys(req.text, 'in')
      let result.ok = v:true
    elseif req.method ==# 'app.close' && m ==# 'n' && !&modified
      call feedkeys(":quit\<CR>", 'in')
      let result.ok = v:true
    endif
  endif
  call ch_sendraw(a:channel,json_encode(result) . "\n")
endfunction

function! s:connect() abort
  if getftype($AB_TERMINAL_SOCKET) !=# 'socket'
    return
  endif
  let s:ab = ch_open('unix:' . $AB_TERMINAL_SOCKET, {'mode': 'nl', 'callback': function('s:handle'), 'close_cb': function('s:closed')})
  if ch_status(s:ab) ==# 'open'
    call ch_sendraw(s:ab, 'H' . json_encode({'protocol':'ab.bridge@1','fields':['mode','modified'],'capabilities':['state.get','input.key','input.text','app.close']}) . "\n")
  endif
endfunction
augroup ab_terminal
  autocmd!
  if exists('##SafeState')
    autocmd SafeState * ++once call <SID>connect()
  else
    autocmd VimEnter * call <SID>connect()
  endif
augroup END
