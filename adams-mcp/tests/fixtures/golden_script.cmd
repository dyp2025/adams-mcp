! 金标准样例（仓库内嵌）：真实脚本应零 error、零 warning。
! 覆盖：注释、续行、块结构、唯一缩写（dyna→DYNAMIC）、表达式值、元组参数。
part create rigid_body name_and_position part_name=p1
marker create marker_name=m1 &
    location=1, 2, 3 &
    orientation=0d, 0d, 0d
variable create variable_name=dv_x real_value=33
if condition=(eval(dv_x > 0))
    variable modify variable_name=dv_x real_value=44
else
    variable set variable_name=dv_x real_value=0
end
simulation single_run transient type=dyna end_time=2.0 number_of_steps=100
