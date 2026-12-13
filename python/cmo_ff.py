import sys, json, math, time
sys.path.insert(0, r'C:\Users\Administrator\Documents\deepseek-harness\default-workspace\cmo-bridge\python')
import cmo_mcp as m
m.MODE = 'fog'; m.ALLOW_LUA = False
target = int(sys.argv[1])
for i in range(60):
    try:
        st = m.t_time({'action': 'status'})
    except Exception as e:
        print(json.dumps({'error': str(e)[:120]}), flush=True); time.sleep(2); continue
    if st['time'] >= target:
        print(json.dumps({'done': True, 'time': st['time'], 'iso': st['iso']}), flush=True); break
    mins = min(10, max(1, math.ceil((target - st['time']) / 60)))
    try:
        r = m.t_time({'action': 'fast_forward', 'minutes': mins, 'compression': 3, 'max_real_seconds': 80})
        print(json.dumps({'i': i, 'mins': mins, 'adv': r.get('advanced_sim_seconds'), 'real': r.get('real_seconds'), 'end': r.get('end')}), flush=True)
    except Exception as e:
        print(json.dumps({'error': str(e)[:120]}), flush=True); time.sleep(2)
