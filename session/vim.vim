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

function! s:english() abort
  let config = empty($XDG_CONFIG_HOME) ? $HOME . '/.config' : $XDG_CONFIG_HOME
  let path = config . '/ab-de/language'
  try
    return getftype(path) ==# 'file' && getfsize(path) <= 3 && readfile(path, '', 1) ==# ['en']
  catch
    return v:false
  endtry
endfunction

" 只在固定文稿目录中新建文件。永不执行外部提供的路径或命令，也不覆盖旧稿。
function! s:document(method) abort
  let root = $HOME . '/Documents/AB'
  try
    if &buftype !=# '' || !&modifiable || &readonly
      throw 'unsupported'
    endif
    if a:method ==# 'document.save'
      if !&modified
        return v:false
      endif
      if !isdirectory(root)
        call mkdir(root, 'p', 0700)
      endif
      if getftype(root) !=# 'dir'
        throw 'directory'
      endif
      let stem = root . '/' . strftime('%Y%m%d-%H%M%S')
      for number in range(100)
        let path = stem . printf('-%02d.md', number)
        if getftype(path) ==# '' && !bufexists(path)
          execute 'silent noautocmd saveas ' . fnameescape(path)
          echo (s:english() ? 'Saved ' : '已保存 ') . fnamemodify(path, ':t')
          return !&modified ? v:true : v:false
        endif
      endfor
      throw 'occupied'
    endif
    if !empty(bufname()) || &modified || line('$') != 1 || getline(1) !=# ''
      return v:false
    endif
    if getftype(root) ==# 'dir'
      let names = readdir(root, {n -> n =~# '^\d\{8}-\d\{6}-\d\{2}\.md$' && getftype(root . '/' . n) ==# 'file'})
      if !empty(names)
        let path = root . '/' . sort(names)[-1]
        execute 'silent noautocmd edit ' . fnameescape(path)
        normal! G$
        echo (s:english() ? 'Opened ' : '已打开 ') . fnamemodify(path, ':t')
        return v:true
      endif
    endif
    echo s:english() ? 'No documents yet' : '尚无文稿'
  catch
    echohl ErrorMsg
    echo s:english() ? 'Check document folder, permissions and free space' : '文稿操作失败，请检查目录、权限和可用空间'
    echohl None
  endtry
  return v:false
endfunction

function! s:handle(channel, request) abort
  if a:channel isnot s:ab || ch_status(a:channel) !=# 'open' || strlen(a:request) > 8192
    return
  endif
  let req = json_decode(a:request)
  let m = mode(1)
  let state = {'mode': m ==# 'n' ? 'normal' : m ==# 'i' ? 'insert' : 'unknown', 'modified': &modified ? v:true : v:false}
  let state.blank = empty(bufname()) && line('$') == 1 && getline(1) ==# '' ? v:true : v:false
  let state.buffer = bufnr()
  let state.tick = b:changedtick
  let result = {'id': req.id, 'epoch': req.epoch, 'ok': v:false}
  if req.method ==# 'state.get'
    let result.state = filter(state, {k, v -> index(req.fields,k) >= 0})
    let result.ok = v:true
    let s:retry = 1
  elseif index(['n','i'],m) >= 0 && empty(filter(copy(req.require), {k,v -> !has_key(state,k) || state[k] isnot# v}))
    if req.method ==# 'input.key' && m ==# 'n' && index(['h','j','k','l','i','A','u'],req.key) >= 0
      call feedkeys(req.key, 'in')
      let result.ok = v:true
    elseif req.method ==# 'input.key' && m ==# 'i' && req.key ==# 'Escape'
      " 直接回到普通模式，避免单独的 Esc 等待后续终端转义序列。
      call feedkeys("\<C-\>\<C-N>", 'in')
      let result.ok = v:true
    elseif req.method ==# 'input.key' && m ==# 'i' && index(['Return','BackSpace'],req.key) >= 0
      call feedkeys(req.key ==# 'Return' ? "\<CR>" : "\<BS>", 'in')
      let result.ok = v:true
    elseif m ==# 'n' && index(['document.save','document.recent'],req.method) >= 0
      let result.ok = s:document(req.method)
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
    call ch_sendraw(s:ab, 'H' . json_encode({'protocol':'ab.bridge@1','fields':['mode','modified','blank','buffer','tick'],'capabilities':['state.get','input.key','input.text','app.close','document.save','document.recent']}) . "\n")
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
