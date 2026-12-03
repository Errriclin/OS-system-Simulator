"""Create the two Word deliverables from current code and real test evidence.

Run with the Codex bundled Python runtime.  Rendered PDFs/PNGs are QA artifacts.
"""
from pathlib import Path
import ast
import re
import sys
from collections import Counter
from docx import Document
from docx.shared import Cm, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'output'
QA = ROOT / 'tmp' / 'report_qa'
OUT.mkdir(exist_ok=True)
QA.mkdir(parents=True, exist_ok=True)


def font(run, size=None, bold=None, mono=False):
    run.font.name = 'Consolas' if mono else 'Times New Roman'
    run._element.get_or_add_rPr().get_or_add_rFonts().set(qn('w:eastAsia'), '宋体')
    run.font.color.rgb = RGBColor(0, 0, 0)
    if size: run.font.size = Pt(size)
    if bold is not None: run.bold = bold


def make_doc(source=False):
    d = Document()
    sec = d.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.top_margin, sec.bottom_margin = Cm(2.0), Cm(2.0)
    sec.left_margin, sec.right_margin = Cm(2.2), Cm(2.2)
    sec.footer_distance = Cm(0.9)
    for name in ['Normal', 'Title', 'Subtitle', 'Heading 1', 'Heading 2', 'Heading 3']:
        s = d.styles[name]
        s.font.name = 'Times New Roman'
        s.font.color.rgb = RGBColor(0, 0, 0)
        s._element.get_or_add_rPr().get_or_add_rFonts().set(qn('w:eastAsia'), '宋体')
    normal = d.styles['Normal']
    normal.font.size = Pt(10.5 if not source else 10)
    normal.paragraph_format.line_spacing = 1.25
    normal.paragraph_format.space_after = Pt(6)
    for name, size in [('Title',22),('Heading 1',16),('Heading 2',12),('Heading 3',11)]:
        s = d.styles[name]; s.font.size = Pt(size); s.font.bold = True
        s.paragraph_format.space_before = Pt(10)
        s.paragraph_format.space_after = Pt(8)
        s.paragraph_format.keep_with_next = True
    d.styles['Title'].paragraph_format.space_before = Pt(0)
    # The package's default template carries a blue Title border; remove it.
    for style in d.styles:
        for border in list(style._element.iter(qn('w:pBdr'))):
            border.getparent().remove(border)
    p = sec.footer.paragraphs[0]; p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r=p.add_run(); fld=OxmlElement('w:fldSimple'); fld.set(qn('w:instr'),'PAGE'); r._r.addnext(fld)
    d.core_properties.title = '模拟操作系统主干源码' if source else '模拟操作系统课程设计报告'
    d.core_properties.author = ''
    d.core_properties.subject = '操作系统分析与设计实习 题目六'
    return d


def p(d, text, bold=False, size=None, center=False):
    x=d.add_paragraph(); x.paragraph_format.widow_control=True
    if center: x.alignment=WD_ALIGN_PARAGRAPH.CENTER
    r=x.add_run(text); font(r,size,bold)
    return x


def head(d, title, level=1):
    x=d.add_paragraph(title, style=f'Heading {level}')
    for r in x.runs: font(r)
    return x


def page(d, title):
    d.add_page_break(); head(d,title)


def table(d, headers, rows, widths):
    t=d.add_table(rows=1, cols=len(headers)); t.autofit=False
    for i,w in enumerate(widths): t.columns[i].width=Cm(w)
    for i,text in enumerate(headers): t.rows[0].cells[i].text=str(text)
    for row in rows:
        for cell,text in zip(t.add_row().cells,row): cell.text=str(text)
    for ri,row in enumerate(t.rows):
        trPr=row._tr.get_or_add_trPr()
        no_split=OxmlElement('w:cantSplit'); trPr.append(no_split)
        if ri==0:
            repeat=OxmlElement('w:tblHeader'); trPr.append(repeat)
        for ci,cell in enumerate(row.cells):
            cell.width=Cm(widths[ci]); cell.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.CENTER
            tcPr=cell._tc.get_or_add_tcPr()
            borders=OxmlElement('w:tcBorders')
            for edge in ['top','left','bottom','right']:
                e=OxmlElement('w:'+edge); e.set(qn('w:val'),'single'); e.set(qn('w:sz'),'4'); e.set(qn('w:color'),'D9D9D9'); borders.append(e)
            tcPr.append(borders)
            margins=OxmlElement('w:tcMar')
            for edge,value in [('top','75'),('bottom','75'),('left','90'),('right','90')]:
                e=OxmlElement('w:'+edge); e.set(qn('w:w'),value); e.set(qn('w:type'),'dxa'); margins.append(e)
            tcPr.append(margins)
            sh=OxmlElement('w:shd'); sh.set(qn('w:fill'),'DCE6F1' if ri==0 else ('F5F7FA' if ri%2==0 else 'FFFFFF')); tcPr.append(sh)
            for para in cell.paragraphs:
                para.paragraph_format.space_after=Pt(1); para.paragraph_format.space_before=Pt(1)
                para.paragraph_format.line_spacing=1.05
                if ci==0 and widths[ci]<3: para.alignment=WD_ALIGN_PARAGRAPH.CENTER
                for r in para.runs: font(r,9.5,ri==0)
    d.add_paragraph().paragraph_format.space_after=Pt(0)
    return t


def code(d, text, size=9, line_numbers=None):
    lines=text.splitlines()
    for i,line in enumerate(lines):
        para=d.add_paragraph()
        para.paragraph_format.space_after=Pt(0); para.paragraph_format.space_before=Pt(0)
        para.paragraph_format.line_spacing=1.0
        para.paragraph_format.widow_control=False
        prefix=f'{line_numbers+i:4d}  ' if line_numbers is not None else ''
        r=para.add_run(prefix+line); font(r,size,mono=True)
    d.add_paragraph().paragraph_format.space_after=Pt(0)


def picture(d, path, caption, width=16.5):
    para=d.add_paragraph(); para.alignment=WD_ALIGN_PARAGRAPH.CENTER
    para.paragraph_format.keep_with_next=True
    para.add_run().add_picture(str(path),width=Cm(width))
    p(d,caption,center=True,size=9)


def diagrams():
    fpath='C:/Windows/Fonts/msyh.ttc'
    f=ImageFont.truetype(fpath,32); small=ImageFont.truetype(fpath,26)
    im=Image.new('RGB',(1600,760),'white'); dr=ImageDraw.Draw(im)
    def box(rect,title,sub=None):
        dr.rounded_rectangle(rect,radius=14,fill='#EDF3F8',outline='#546C80',width=3)
        x0,y0,x1,y1=rect
        dr.text(((x0+x1)/2,y0+24),title,fill='black',font=f,anchor='mt')
        if sub: dr.text(((x0+x1)/2,y0+78),sub,fill='#273E50',font=small,anchor='mt')
    def arrow(a,b):
        dr.line([a,b],fill='#546C80',width=4)
        x,y=b; dr.polygon([(x,y),(x-10,y-16),(x+10,y-16)],fill='#546C80')
    box((360,20,1240,150),'Python Tkinter 图形界面','文件树  CPU状态  内存  设备  磁盘  日志')
    arrow((800,150),(800,205))
    box((360,205,1240,320),'ctypes DLL 接口','命令输入  单步推进  JSON状态快照')
    for x,title,sub in [(40,'文件系统与编译','目录  FAT  字节码'),(560,'进程与CPU','PCB  调度  中断'),(1080,'内存与设备','分区  分配  等待')]:
        box((x,385,x+480,520),title,sub)
        dr.line([(800,320),(800,350),(x+240,350),(x+240,370)],fill='#546C80',width=4)
        arrow((x+240,370),(x+240,385))
    box((360,600,1240,735),'C 内核维护唯一的模拟状态','disk磁盘文件  512字节用户内存  统一时钟')
    for x in [280,800,1320]:
        dr.line([(x,520),(x,555),(800,555),(800,585)],fill='#546C80',width=4)
    arrow((800,585),(800,600))
    path=QA/'architecture.png'; im.save(path)
    return path


def evidence():
    text=(OUT/'test-results.txt').read_text(encoding='utf-8-sig',errors='replace')
    match=re.search(r'Ran (\d+) tests in ([0-9.]+)s',text)
    if not match or not re.search(r'\nOK\s*$',text):
        raise RuntimeError('Complete successful test log required before reporting results')
    counts=Counter(re.findall(r'\((test_\w+)\.',text))
    return int(match.group(1)),match.group(2),counts


def report():
    total,seconds,counts=evidence()
    d=make_doc()
    p(d,'华南农业大学信息 软件学院',center=True,size=14)
    title=d.add_paragraph('操作系统分析与设计实习\n课程设计报告',style='Title'); title.alignment=WD_ALIGN_PARAGRAPH.CENTER
    p(d,'题目六 模拟操作系统实现',center=True,size=17,bold=True)
    p(d,'C 语言模拟内核与 Python 图形界面',center=True,size=12)
    p(d,'班级  待填写                 课程学期  待填写',size=11)
    table(d,['学号','姓名','分工','工作量比例','成绩'],[['待填写','待填写','按实际填写','待填写','教师填写']], [3.1,2.3,5.1,3.1,3.0])
    p(d,'小组成员按实际人数补充，工作量比例和分工应与实际完成情况一致。',size=9)
    head(d,'自我评价',2)
    p(d,'待本人结合对调度、存储、设备和文件系统的理解填写。')
    p(d,'________________________________________________________________')
    p(d,'________________________________________________________________')
    head(d,'教师评语',2)
    table(d,['评价项目','评定'],[
        ['题目内容和要求完成情况','优 □  良 □  中 □  差 □'],
        ['对算法原理的理解程度','优 □  良 □  中 □  差 □'],
        ['程序设计水平','优 □  良 □  中 □  差 □'],
        ['程序运行效果及正确性','优 □  良 □  中 □  差 □'],
        ['报告结构清晰程度','优 □  良 □  中 □  差 □'],
        ['总结和分析详尽程度','优 □  良 □  中 □  差 □']], [9.1,7.5])
    p(d,'教师签名 __________________       日期 __________________',size=10)

    page(d,'一 需求分析')
    p(d,'本系统实现可交互的单用户多道程序模拟操作系统。C 内核管理 CPU、进程、内存、独占设备和磁盘文件，Python 界面负责操作入口与状态显示。用户能够编辑模拟程序、创建进程并逐步观察调度、阻塞、唤醒和资源回收。模拟对象是程序内部的数据结构，不访问宿主操作系统的进程控制块或真实设备。')
    head(d,'1 功能和资源范围',2)
    table(d,['对象','配置及行为'],[
        ['CPU与调度','单CPU；时间片轮转；时间片长度6；支持闲逛状态'],
        ['进程','PCB数组10项；空白、就绪、阻塞队列；随机或手动创建'],
        ['内存','用户区512字节；首次适配动态分区；回收与合并；取指保护'],
        ['设备','A类2台、B类3台、C类3台；独占使用；同类等待队列FIFO'],
        ['磁盘','256个64字节块；总容量16384字节；FAT显式链接'],
        ['初始内容','5个目录、15个文件，其中10个可执行文件'],
        ['持久化','保留模拟磁盘；重启清空CPU、进程、内存和设备运行态']], [3.0,13.6])
    head(d,'2 输入与输出',2)
    p(d,'输入包括文件命令、编辑器文本、程序路径、随机种子和运行控制。模拟路径必须为绝对路径，名称包含1至3个ASCII字母、数字或下划线，文件扩展名至多1位，名称区分大小写。普通文本使用UTF-8，长度按字节计算；可执行文件扩展名为e。')
    p(d,'输出包括目录树、逐块磁盘占用、进程队列、运行寄存器、内存分配归属、设备占用与等待情况、事件日志和完成结果。非法输入显示原因；失败的编辑或文件操作不得把原有内容替换成部分结果。')
    head(d,'3 验收目标',2)
    p(d,'通过可重复的场景验证模块协作：运行超过6条指令的程序观察切换；并发请求同类设备观察排队；制造内存不足观察等待及回收；创建跨块文件并重启确认数据保留。正常输入和错误输入均纳入自动化测试。')

    page(d,'二 概要设计')
    p(d,'系统采用界面与内核分离结构。Python 通过ctypes调用64位C动态库，命令和计时推进均进入同一个内核。界面从JSON快照读取状态，不自行计算调度结果或维护另一份文件系统。所有DLL调用在界面事件线程中串行执行，每次只推进有限工作量。')
    picture(d,diagrams(),'图1 系统模块与调用关系')
    table(d,['文件','职责'],[
        ['src/core.c','导出DLL接口、命令分派、错误信息和事件日志、JSON汇总'],
        ['src/fs.c','盘块读写、FAT、目录与属性、文件操作、磁盘检查'],
        ['src/vm.c','指令文本与单字节编码之间的转换'],
        ['src/sim.c','CPU与PSW、进程原语、调度、分区内存、设备和随机到达'],
        ['gui/bridge.py','ctypes参数声明、编码、返回值和错误转换'],
        ['gui/app.py','实验控制台、编辑器、命令输入、定时刷新与状态绘制']], [4.0,12.6])
    p(d,'启动时先装入DLL，再挂载指定磁盘。磁盘不存在时初始化示例内容；磁盘存在时读取并校验。挂载成功后保持暂停，用户可先浏览文件，再选择单步或连续运行。')

    page(d,'二 概要设计中的数据结构')
    head(d,'1 核心数据结构',2)
    table(d,['结构','关键字段','用途'],[
        ['PCB数组','PID、状态、PC、AX、IR、PSW、基址、长度、阻塞原因','最多10个已创建进程'],
        ['Registers','PC、AX、IR、PSW、剩余时间片','当前CPU现场'],
        ['Partition链表','起址、大小、占用PID、下一节点','覆盖完整512字节用户区'],
        ['Queue','PCB数组下标、元素数','空白、就绪、阻塞及设备等待队列'],
        ['Device数组','类型、名称、占用PCB、剩余使用时间','8台独占设备'],
        ['Pending队列','请求编号、路径、指令快照、长度','最多64个等待装入请求'],
        ['Result记录','PID、程序路径、最终x、结束时间、原因','保留最近128条完成结果']], [3.0,7.0,6.6])
    head(d,'2 状态转换',2)
    p(d,'创建请求首先读取可执行文件并保存指令快照。资源足够时分配PCB和连续内存，进入就绪队列；否则留在等待装入队列。调度器从就绪队列首部选取进程并恢复寄存器。时间片结束时保存现场并排到队尾。I/O请求使进程阻塞；设备服务完成后进入就绪队尾。end使进程撤销并回收资源。')
    p(d,'等待装入的请求不占PCB；已创建的阻塞进程仍占PCB和内存。两类等待分别展示，避免将内存不足误认为设备阻塞。无就绪进程时使用专用闲逛执行路径，不消耗普通PCB或用户内存，时钟和设备继续运行。')
    head(d,'3 对外接口',2)
    p(d,'os_init挂载磁盘；os_command接收命令与可选文本载荷；os_step推进一个单位；os_reset仅重置运行态；os_auto控制随机到达；os_get_file读取文本；os_get_snapshot读取状态；os_check验证不变量；os_close关闭磁盘。C接口以0表示成功、负值表示失败，错误文本由os_last_error提供。')
    p(d,'DLL返回的字符串由C管理，Python立即复制解码，不释放借用指针。宿主磁盘路径采用宽字符参数，以支持含中文的Windows目录。JSON快照缓冲区为1 MiB，长路径和满历史记录组合已纳入边界测试。')

    page(d,'三 详细设计中的文件系统')
    p(d,'disk为固定16384字节的二进制磁盘映像。盘块按编号定位并读写，FAT元数据缓存在内存；提交操作时写回对应FAT块。目录和文件内容依据盘块链访问。')
    table(d,['物理块','内容'],[['0、1、3、4','依次存放FAT的256个单字节表项'],['2','根目录，固定64字节，共8个目录项'],['5至255','子目录和文件的数据块']], [3.3,13.3])
    table(d,['字节偏移','字段','长度'],[['0至2','名称，不足长度补0','3字节'],['3','扩展名，目录无扩展名','1字节'],['4','属性，含目录、普通文件、只读标志','1字节'],['5','起始盘块号','1字节'],['6至7','逻辑字节长度，小端存储','2字节']], [3.1,9.9,3.6])
    p(d,'属性字节按位编码：只读为1，系统为2，普通文件为4，目录为8。FAT值0表示空闲，1表示链结束，2表示系统保留，5至255表示下一块编号。文件至少独占一个块，即使逻辑长度为0也分配一块。根目录满8项时拒绝新增；子目录可申请新块扩展，删除空目录时回收其全部块。')
    head(d,'文件写入与失败处理',2)
    code(d,'解析绝对路径并检查父目录和属性\n计算所需块数 max(1, ceil(字节长度 / 64))\n记录本次涉及块的修改前内容与FAT\n申请或回收盘块并写入新内容\n更新目录项的首块与逻辑长度\n写回FAT并提交\n若中途失败则恢复本次修改前内容',9)
    p(d,'只读文件拒绝写入和删除。copy分配独立盘块并保持文本或可执行类型。rmdir拒绝根目录和非空目录。启动检查磁盘长度、目录结构、FAT链、块所有权与可执行编码；已有磁盘损坏时返回错误，保留原文件。操作回滚用于一般运行错误，不提供断电恢复保证。')

    page(d,'三 详细设计中的指令编码')
    p(d,'用户在编辑器中输入文本指令，保存时由C编译器验证后编码。磁盘中的可执行文件和装入后的程序均为单字节指令序列。读取可执行文件时反解为文本，便于编辑和展示。')
    table(d,['指令','字节编码','执行语义'],[
        ['x=0 至 x=99','0至99','AX赋值'],['x++','100','AX按8位无符号数加1'],['x--','101','AX按8位无符号数减1'],['end','102','设置结束中断标志'],['!A1 至 !A9','103至111','申请A类设备，服务1至9单位'],['!B1 至 !B9','112至120','申请B类设备，服务1至9单位'],['!C1 至 !C9','121至129','申请C类设备，服务1至9单位']], [4.8,3.0,8.8])
    p(d,'130至255为非法指令编码。AX初值为0，255自增后为0，0自减后为255。空白行允许忽略，最后一条有效指令必须是end，end后不能再有其他指令。指令语法错误报告行号，缺少end等整体错误报告原因；编译失败时原有磁盘文件不变。')
    head(d,'编译流程伪码',2)
    code(d,'对输入文本逐行处理\n    去除行首行尾空白\n    若为空行则继续\n    若已经遇到end则报告尾部多余指令\n    匹配赋值 增减 I/O 或end语法\n    检查立即数和设备时间范围\n    将对应字节追加到输出缓冲\n要求至少一条指令且以end结束\n全部检查通过后才写入模拟磁盘',9)
    head(d,'文件长度与装入长度',2)
    p(d,'例如70条指令在磁盘占2个64字节块，但目录记录逻辑长度70，进程只分配70字节用户内存。普通文本按UTF-8字节计长，中文可跨盘块存储；字符#不作为结束符。可执行文件可保存超过512条指令，但创建进程时会明确拒绝装入超过用户区容量的程序。')

    page(d,'三 详细设计中的CPU和中断')
    p(d,'CPU(void)先处理中断、尝试装入等待请求并选择就绪进程，再按PC从该进程的内存分区取出一条指令。PC是进程内偏移，每次取指都验证0≤PC<程序长度，实际地址为基址加PC。取指后更新IR和PC，执行指令并消耗一个时间单位。')
    table(d,['PSW位','事件','处理动作'],[['bit0','程序结束','输出最终x，撤销进程，回收PCB和内存'],['bit1','时间片结束','保存寄存器，移到就绪队尾，再调度'],['bit2','I/O完成','逐项处理完成事件，释放设备并唤醒完成者']], [2.1,3.2,11.3])
    head(d,'单步流程伪码',2)
    code(d,'保存本单位开始时各设备的占用者\n根据种子和到达时刻产生创建请求\nCPU检查PSW  装入等待请求  调度\nCPU最多执行一条指令\n系统时钟增加1\n只递减本单位开始时已占用且占用者未变的设备\n将所有完成设备加入事件列表并设置I/O位\n处理结束 I/O完成 时间片结束中断\n再次装入等待请求并调度  不再取指',9)
    p(d,'结束优先于同拍时间片耗尽，防止已经撤销的PCB重新入队。I/O指令立即阻塞当前进程，不再产生使它错误回到就绪队列的片尽事件。多个设备同拍完成时使用事件列表承载全部完成者，PSW的I/O位表示有事件待处理，列表清空后才完成本轮处理。')
    head(d,'时间边界示例',2)
    p(d,'仅运行“!A1、x=7、end”时：第1步发出请求且进程阻塞；第2步CPU闲逛，设备完成一个完整服务单位并唤醒进程；第3步执行赋值；第4步执行end并产生最终结果7。end与时间片中断在该步结束边界处理，不额外增加一次空转单位。')

    page(d,'三 详细设计中的内存和设备')
    head(d,'1 首次适配与内存回收',2)
    p(d,'分区链表按地址顺序覆盖0至511字节。首次适配从链表头寻找第一块足够大的空闲分区，按程序实际长度切分。回收时清零对应用户内存，将分区标为空闲，再合并相邻空闲节点。分区起址、长度和所属PID必须与PCB一致。')
    code(d,'分配(size, pid)\n    顺序查找第一块空闲且长度≥size的分区\n    找不到则等待\n    若长度大于size则分裂出剩余空闲分区\n    设置PID并返回分区起址\n回收(pid)\n    将所属分区置空闲并清零字节\n    顺序合并相邻空闲节点',9)
    p(d,'等待装入采用FIFO，后面的短程序不越过前面暂时装不下的程序。请求保留接收时的指令快照，内存或PCB释放后重试。超过512字节立即拒绝；等待请求最多64项，队列满时提示错误，已存在的请求不受影响。')
    p(d,'自动到达使用固定种子驱动的伪随机序列，从磁盘中选择可装入的可执行文件，相邻到达间隔为1至4个单位。相同磁盘、种子和操作时刻可复现轨迹；系统闲逛时仍继续检查到达时刻。')
    head(d,'2 设备分配与唤醒',2)
    p(d,'每类设备共用一个FIFO等待队列。发出I/O指令时，有空闲设备则分配并进入服务阻塞；没有空闲设备则进入等待设备状态。设备完成后先释放并唤醒原进程，再把设备交给该类队列首个等待者。新的使用者仍保持阻塞，直到自己的倒计时结束。')
    p(d,'设备只对某个单位开始时已经占用的进程递减计时，新申请或在结束边界接手的设备不会在同一单位被提前计时。进程被唤醒后从I/O之后的下一条指令继续执行，避免重复申请设备。')
    head(d,'3 内核不变量',2)
    p(d,'检查项包括每个PCB恰好位于一个队列或CPU、分区连续覆盖512字节、无相邻空闲分区、活跃进程拥有唯一内存分区、每台设备与其阻塞进程一致、等待者不同时占用设备，以及步末没有遗漏的中断。关键模拟测试逐步调用不变量检查接口。')

    page(d,'四 调试分析')
    p(d,'调试采用C内核不变量检查与Python行为测试相结合的方法。测试通过实际DLL操作临时磁盘，再检查状态和磁盘字节；测试代码不另写一套调度器作为替代实现。界面测试同样连接实际内核，检查编辑、属性操作、暂停和状态投影。')
    table(d,['边界问题','采用的处理与验证'],[
        ['第6条指令为end或I/O','结束或阻塞优先，测试确认无重复入队和PCB复活'],
        ['多设备同时结束','完成事件列表逐项消费，测试跨类型及同类型同时完成'],
        ['总空闲足够但不连续','保持等待，前方相邻分区回收合并后再装入'],
        ['磁盘满或源程序非法','失败回滚，比较操作前后磁盘字节和原文件内容'],
        ['运行期间修改磁盘程序','执行与待装入快照保持原内容，验证最终结果'],
        ['已有磁盘被占用或损坏','拒绝挂载或第二写入者，保留已有文件'],
        ['长路径与满历史记录并存','使用1 MiB快照缓冲，验证JSON完整且可解析']], [5.0,11.6])
    head(d,'算法复杂度',2)
    table(d,['操作','时间复杂度','说明'],[['首次适配及回收合并','O(P)','P为分区节点数，最多约2N+1'],['就绪队列取首或删除','O(N)','数组队列需移动元素，N≤10'],['每单位设备倒计时','O(D)','D=8；同拍事件逐项处理'],['FAT链读写','O(B)','B为文件或目录占用块数'],['路径查找','O(E)','E为沿路径遍历的目录项总数'],['内核状态快照','O(F+N+P+D+L)','F为文件项，L为保留日志条数']], [4.3,3.0,9.3])
    p(d,'规模受课程参数限制，数组队列的移动成本较小，优先保证状态关系清楚。文件操作维护修改前内容用于失败恢复，不能据此保证宿主断电时的事务持久性。当前未实现死锁检测、虚拟内存、真实I/O传输或多用户权限；这些不属于本模拟器的运行模型。')
    head(d,'个人体会',2)
    p(d,'待本人填写。可结合一次实际调度跟踪、一次资源等待问题及对模块协作的理解，说明自己完成的工作和仍需改进的地方。')

    page(d,'五 用户使用说明')
    head(d,'1 启动与文件位置',2)
    p(d,'运行便携包中的dist/OSLab/OSLab.exe，并保留整个OSLab文件夹和_internal目录。运行包面向Windows x64，建议放在当前用户可写的位置。首次启动会在运行目录下创建data/disk，以后自动挂载已有磁盘。')
    p(d,'从源码启动时先执行scripts/build.ps1生成build/os_core.dll，再运行gui/app.py或双击launch.cmd。源码启动需要64位Python与Tkinter以及用于构建的Visual Studio C编译工具；内核与Python位数必须一致。可通过--disk参数指定单独的模拟磁盘。')
    head(d,'2 常用命令',2)
    table(d,['命令示例','操作说明'],[['create /usr/new.e','创建文件并进入文本编辑'],['write /usr/new.e','编辑已有文件'],['type /usr/new.e','显示文件文本或解码后的指令'],['copy /usr/new.e /usr/cpy.e','复制为独立文件'],['delete /usr/cpy.e','删除文件并回收盘块'],['mkdir /new','新建目录'],['rmdir /new','删除空目录'],['change /usr/new.e ro','设为只读，rw取消只读'],['run /usr/new.e','创建进程或进入等待装入队列'],['auto on 或 auto off','开关自动随机到达'],['seed 42','设置种子并关闭自动到达'],['reset 或 format','分别重置运行态或初始化磁盘']], [7.0,9.6])
    p(d,'路径是模拟磁盘内的路径，并非Windows真实文件路径。文件操作既可通过命令输入区，也可通过文件树按钮完成。选中只读文件时可查看内容，但保存和删除会被内核拒绝。')

    page(d,'五 典型演示操作')
    head(d,'1 时间片轮转',2)
    p(d,'在文件树中选择/bin/p02.e，连续两次点击运行程序创建两个进程。保持自动到达关闭，逐次单步观察。某个进程执行6条指令后，剩余时间片被重设，另一进程从自己的PC和AX开始运行；原进程保留现场并排在就绪队列尾部。')
    head(d,'2 设备竞争',2)
    p(d,'重置模拟后，依次运行/bin/p03.e、/bin/p04.e、/bin/p05.e。三个程序都申请A类设备，而系统只有A1和A2。前两个申请者进入设备服务，第三个等待；设备释放后第三个获得设备，状态仍为阻塞，直至自己的I/O完成。')
    head(d,'3 编辑和持久化',2)
    p(d,'在/usr目录创建new.t，输入中文和字符#后保存，关闭并重新打开程序，内容应保持不变。创建new.e并输入下列指令；保存后运行，完成结果为10。若把!A3改为!A0，保存应被拒绝且原文件内容保持不变。')
    code(d,'x=10\nx++\n!A3\nx--\nend',10)
    head(d,'4 运行控制的区别',2)
    p(d,'开始运行按选定速度反复推进；单步只推进一个模拟单位。暂停冻结系统时间和全部设备计时。重置清除运行与等待请求、释放PCB和内存，但不删除磁盘文件。初始化磁盘需用户确认并先清空运行态，会重建示例文件，因此应先保存需要保留的内容。')
    head(d,'5 读取界面',2)
    p(d,'PC表示下一条取指的位置，界面的“下一条指令”与其对应；IR表示最近取入的字节。PSW在步末处理中断后通常已清零，置位和处理过程可在日志中查看。内存图显示分区起址、大小和PID，磁盘图显示每块归属。完成结果页保留最近128条结果，内核快照保留最近256条事件；界面日志文本会继续累积并定期裁剪。')

    page(d,'六 测试与运行结果')
    p(d,f'本次自动化测试记录包含{total}项测试，全部通过，记录耗时{seconds}秒。结果来自output/test-results.txt，覆盖文件系统、模拟内核、界面和集成行为。测试使用独立临时磁盘，不修改用户演示数据；关键模拟测试逐步检查资源和队列不变量。')
    table(d,['测试组','数量','结果'],[['文件系统',counts['test_fs'],'全部通过'],['模拟内核',counts['test_sim'],'全部通过'],['集成与压力',counts['test_integration'],'全部通过'],['图形界面集成',counts['test_gui'],'全部通过']], [7.0,3.0,6.6])
    table(d,['场景与输入','实际检查结果'],[
        ['两个9条指令程序按片长6运行','第6单位切换，最终x均为17，总时钟18'],
        ['!A1  x=7  end','第2单位完成设备服务，第4单位结束，x=7'],
        ['A1与A2同时完成且有两个等待者','按FIFO分别接手，倒计时保留完整新时长'],
        ['三个150字节进程再申请180字节','碎片时等待，合并出连续空间后从起址0装入'],
        ['10个PCB加64个等待请求','第75个请求被拒绝，既有状态不变'],
        ['70条指令文件','磁盘占2块，用户内存只分配70字节'],
        ['改写正在运行或等待的程序后删除文件','已接收程序保持快照内容并正常完成'],
        ['写入中文和#并重启','内容逐字节保持，运行态从时钟0开始'],
        ['磁盘满 非法语法 只读写入 非空目录删除','明确报错，原内容和分配状态不被部分改写'],
        ['相同种子和相同操作重复执行','逐单位状态轨迹一致']], [8.2,8.4])
    p(d,'测试命令为python -m unittest discover -s tests -v。另有4项便携运行验证通过：从含中文和空格的路径及无关工作目录启动；PATH不包含Python或编译器时创建16384字节磁盘；打包内核执行进程并在重启后保留磁盘字节与UTF-8内容；损坏磁盘启动失败且原文件不变。记录见output/portable-verification.txt。',size=9.5)

    page(d,'六 运行界面与状态观察')
    picture(d,OUT/'screenshots'/'01-console.png','图2 初始化后的实验控制台',16.5)
    p(d,'初始化界面显示系统时钟0、CPU为IDLE，文件树可浏览预建程序。创建进程后，C内核快照驱动队列、内存和设备视图更新。运行控制区提供连续运行、单步、重置、随机种子和速度选择。')
    head(d,'演示数据与观察方法',2)
    p(d,'截图场景额外在/usr创建io.e，并运行三个该程序实例及/bin/p10.e。io.e请求A类设备并在完成后继续计算；p10.e包含80条指令，用于同时观察持续CPU执行和跨盘块程序装入。')
    p(d,'观察设备竞争时，应同时检查进程状态、阻塞原因、设备占用者和等待队列。仅看到进程变色不足以说明阻塞正确，设备完成后还需要验证其从保存的PC继续执行以及最终结果。')
    p(d,'报告中的图2至图4取自程序实际运行窗口。完整自动化测试名称和逐项结果保存在output/test-results.txt，主干实现代码另附Word文档，完整源码保存在src、include和gui目录。')
    head(d,'参考资料',2)
    p(d,'操作系统分析与设计实习指导书 第二版，题目六第25至33页，文件管理参考题目五第17至24页，报告要求第5页。Python标准库ctypes和tkinter文档。项目README.md与INTERFACE.md。',size=9.5)

    page(d,'六 设备竞争与完成结果')
    picture(d,OUT/'screenshots'/'02-device-contention.png','图3 系统时间5时的设备竞争状态',15.4)
    p(d,'PID 1和2正在使用A类设备，PID 3等待A类设备；PID 4继续占用CPU，说明设备服务与CPU推进能够交错进行。',size=9.5)
    picture(d,OUT/'screenshots'/'03-results.png','图4 完成结果及系统闲逛状态',15.4)
    p(d,'实际完成结果中三个io.e进程的最终x均为21，p10.e最终x为83；完成后就绪和阻塞队列为空，CPU进入IDLE，512字节用户内存全部回收并合并。',size=9.5)
    target=OUT/'课程设计报告.docx'; d.save(target)
    return target


def extract_c(path,name):
    lines=path.read_text(encoding='utf-8-sig').splitlines()
    pattern=re.compile(r'^(?:static\s+)?(?:OS_API\s+)?[\w* ]+\b'+re.escape(name)+r'\s*\([^;]*\)\s*\{')
    start=next(i for i,line in enumerate(lines) if pattern.search(line))
    depth=0; opened=False
    # These selected functions do not contain unmatched brace characters in strings.
    for i in range(start,len(lines)):
        depth += lines[i].count('{')-lines[i].count('}')
        opened = opened or '{' in lines[i]
        if opened and depth==0: return start+1,'\n'.join(lines[start:i+1])
    raise ValueError(name)


def extract_py(path,name):
    text=path.read_text(encoding='utf-8-sig'); lines=text.splitlines()
    tree=ast.parse(text)
    cls,method=name.split('.')
    node=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name==cls)
    fun=next(n for n in node.body if isinstance(n,ast.FunctionDef) and n.name==method)
    return fun.lineno,'\n'.join(lines[fun.lineno-1:fun.end_lineno])


def source_doc():
    d=make_doc(source=True)
    d.add_paragraph('模拟操作系统主干源码',style='Title')
    p(d,'本文件整理课程设计的关键实现函数，供结合报告阅读与审核。代码直接从当前项目源码提取，保留函数原文；左侧数字为原文件行号。完整程序还包含类型定义、辅助函数、错误处理和状态显示代码，应以项目源码目录为准。')
    p(d,'开发语言为C与Python。C内核通过共享头include/os_shared.h定义接口，编译为build/os_core.dll；Python界面通过ctypes调用。构建与运行方法见README.md。')
    table(d,['模块','完整源码位置'],[['文件系统','src/fs.c'],['指令编译与反解','src/vm.c'],['CPU 进程 内存 设备','src/sim.c'],['DLL接口与命令','src/core.c'],['界面桥接与交互','gui/bridge.py 和 gui/app.py']], [6.0,10.6])
    p(d,'函数节选顺序按内存、进程、CPU、中断、时间推进、磁盘写入、指令编译与界面调用组织。源码中的英文日志用于记录执行轨迹，界面状态文字由Python显示层转换。')
    selections=[
      ('一 首次适配和空闲分区合并','src/sim.c',['memory_allocate','memory_release'],'分配按链表顺序选择首个足够大的空闲分区；回收后合并相邻空闲节点。'),
      ('二 进程创建和撤销','src/sim.c',['process_create','process_destroy'],'创建申请PCB和实际长度内存，撤销记录结果并归还两种资源。'),
      ('三 阻塞唤醒和调度','src/sim.c',['process_block','process_awake','dispatch'],'阻塞保存CPU现场；唤醒进入就绪队尾；调度恢复现场并重设时间片。'),
      ('四 CPU取指执行和保护','src/sim.c',['CPU'],'每次取指前处理中断并检查基址和界限，每次调用最多执行一条指令。'),
      ('五 三类中断处理','src/sim.c',['service_interrupts'],'程序结束先处理；多个I/O完成由列表逐项处理；时间片结束保存现场并轮转。'),
      ('六 统一时钟和创建请求','src/sim.c',['sim_step','sim_request'],'单步记录原设备占用者，保证新申请设备不提前计时；创建请求保存指令快照。'),
      ('七 文件写入和磁盘分配','src/fs.c',['fs_write'],'文件按块独占存储，写入更新FAT和目录项；失败恢复本次操作涉及的内容。'),
      ('八 文件删除与保护','src/fs.c',['fs_delete'],'删除校验类型、只读属性与目录是否为空，再回收全部盘块。'),
      ('九 指令文本编译','src/vm.c',['vm_compile'],'逐行验证语法和操作数范围，输出单字节编码，确保以end结束。'),
      ('十 Python调用和界面推进','gui/bridge.py',['Kernel.step','Kernel.snapshot','Kernel.command'],'Python仅调用C接口并解码状态，不自行计算模拟结果。'),
    ]
    manifest=[]
    for title,rel,names,description in selections:
        page(d,title); p(d,description,size=9.5)
        path=ROOT/rel
        for name in names:
            lineno,text=extract_py(path,name) if rel.endswith('.py') else extract_c(path,name)
            p(d,f'{rel}  第{lineno}行起  {name}',size=9,bold=True)
            code(d,text,size=9,line_numbers=lineno)
            manifest.append((rel,name,lineno,len(text.splitlines())))
    target=OUT/'主干源码.docx'; d.save(target)
    (QA/'source-excerpts.txt').write_text('\n'.join(map(str,manifest)),encoding='utf-8')
    return target


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    for result in [report(),source_doc()]: print(result)
