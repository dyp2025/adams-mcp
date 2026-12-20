! 金标准样例（仓库内嵌）：注释头定义版宏文件，应零 issue。
! 覆盖：USER_ENTERED_COMMAND、限定词 t/c/d/u、c=1,0、带单位默认值、END_OF_PARAMETERS。
!USER_ENTERED_COMMAND demo cyl create
!HELP_STRING: 金标准样例：注释头定义版。
!$name:t=string:c=1:d=demo
!$length:t=real:u=(200.0mm)
!$mode:t=list(fast,full):c=1:d=fast
!$mount:t=part:c=1,0:d=(none)
!END_OF_PARAMETERS
geometry create shape cylinder &
    cylinder_name=.MODEL.PART.CYLINDER &
    length=$length &
    radius=50.0 &
    angle=360.0d &
    center_marker=.MODEL.PART.MARKER_1
