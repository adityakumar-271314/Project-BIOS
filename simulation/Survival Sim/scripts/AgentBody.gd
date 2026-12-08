extends CharacterBody2D

const POS_Q := Vector2(0.01, 0.01)
const VEL_Q := Vector2(0.05, 0.05)
const NRM_Q := Vector2(0.01, 0.01)
const RAY_MAX_DIST := 200.0

@onready var ray_c: RayCast2D = $Sensors/RayCenter
@onready var ray_l: RayCast2D = $Sensors/RayLeft
@onready var ray_r: RayCast2D = $Sensors/RayRight
@onready var proximity_sensor: Area2D = $Sensors/ProximitySensor

var current_normals: Array[Vector2] = []
var prev_vel: Vector2 = Vector2.ZERO
var consumed_food_ids: Array[int] = []


func _get_ray_norm(ray: RayCast2D) -> float:
	if ray and ray.is_colliding():
		var dist := ray.global_position.distance_to(ray.get_collision_point())
		return snappedf(dist / RAY_MAX_DIST, 0.0001)
	return 1.0


func get_sensory_data() -> Dictionary:
	var cur_vel := get_real_velocity().snapped(VEL_Q) # snap BEFORE differencing for accel
	var snapped_pos := global_position.snapped(POS_Q)
	var delta := get_physics_process_delta_time()

	var accel := (cur_vel - prev_vel) / delta if delta > 0.0 else Vector2.ZERO
	prev_vel = cur_vel

	var physically_stuck := velocity.length() > 10.0 and cur_vel.length() < 15.0

	var normals_data: Array[Dictionary] = []
	for n in current_normals:
		normals_data.append({"x": n.x, "y": n.y})

	var data := {
		"delta": delta,
		"accel": {"x": accel.x, "y": accel.y},
		"ray_c": _get_ray_norm(ray_c),
		"ray_l": _get_ray_norm(ray_l),
		"ray_r": _get_ray_norm(ray_r),
		"current_rotation": snappedf(rotation, 0.001),
		"is_stuck": physically_stuck,
		"collision_normals": normals_data,
		"sensed_objects": [],
		"global_x": snapped_pos.x,
		"global_y": snapped_pos.y
	}

	var detections: Array = proximity_sensor.get_overlapping_bodies() + proximity_sensor.get_overlapping_areas()
	var forward := Vector2.RIGHT.rotated(rotation)

	for obj in detections:
		if not is_instance_valid(obj) or obj == self or (obj is StaticBody2D and obj.name == "Walls"):
			continue

		var target: Node = obj
		if not (obj.is_in_group("food") or obj.is_in_group("hazard") or obj.is_in_group("landmark")):
			var parent: Node = obj.get_parent()
			if is_instance_valid(parent):
				target = parent

		var obj_type := "unknown"
		if target.is_in_group("food"):
			obj_type = "food"
		elif target.is_in_group("hazard"):
			obj_type = "hazard"
		elif target.is_in_group("landmark"):
			obj_type = "landmark"

		if obj_type != "unknown" and target is Node2D:
			var to_obj: Vector2 = target.global_position - global_position
			var u_id := -1

			if target.has_meta("unique_id"):
				u_id = target.get_meta("unique_id")
			elif target.get_parent() and target.get_parent().has_meta("unique_id"):
				u_id = target.get_parent().get_meta("unique_id")

			data["sensed_objects"].append({
				"id": int(u_id),
				"type": obj_type,
				"dist": snappedf(to_obj.length(), 0.01),
				"angle": snappedf(forward.angle_to(to_obj), 0.001)
			})

	data["sensed_objects"].sort_custom(func(a, b):
		if a["type"] != b["type"]:
			return a["type"] < b["type"]
		return a["id"] < b["id"]
	)

	data["consumed_food_ids"] = consumed_food_ids.duplicate()
	return data


func execute_move(motor_data: Dictionary) -> void:
	var delta := get_physics_process_delta_time()
	rotation += float(motor_data.get("steer", 0.0)) * delta * 4.0
	velocity = Vector2.RIGHT.rotated(rotation) * (float(motor_data.get("thrust", 0.0)) * 150.0)
	move_and_slide()
	global_position = global_position.snapped(POS_Q) # re-converge state each tick

	# Update collision normals IMMEDIATELY after moving
	current_normals.clear()
	for i in range(get_slide_collision_count()):
		var n := get_slide_collision(i).get_normal().snapped(NRM_Q)
		if not current_normals.has(n):
			current_normals.append(n)

	current_normals.sort_custom(func(a, b):
		if a.x != b.x:
			return a.x < b.x
		return a.y < b.y
	)
	
