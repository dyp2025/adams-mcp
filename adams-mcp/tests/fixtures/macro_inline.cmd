! 金标准样例（仓库内嵌）：内联定义版宏文件（事实 136），应零 issue。
! 头部参数定义被删除，参数在命令正文首次出现处定义，没有 END_OF_PARAMETERS。
!USER_ENTERED_COMMAND demo cyl create inline
! deleted
! deleted
geometry create shape cylinder &
    cylinder_name=.MODEL.PART.CYLINDER &
    length=$cyl_length:t=real:u=(200.0mm) &
    radius=$cyl_radius:t=real:u=(50.0mm) &
    angle=360.0d
