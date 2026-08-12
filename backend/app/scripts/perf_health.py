import asyncio
import time
import httpx

#1、worker是“虚拟工人”，一个工人负责连续发N个请求
async def worker(n, results):
    async with httpx.AsyncClient(timeout=10) as client:#复用连接，比每次新建快
        for _ in range(n):
            t0 = time.perf_counter()
            try:
                r = await client.get(f"http://localhost:8000/health")
                code = r.status_code
            except:
                code = 0    #0表示这次请求挂了
            latency = (time.perf_counter() - t0) * 1000   #单次耗时，毫秒
            results.append((latency, code))  #收集（耗时，状态码）

#2.gather 是“同时开跑”--这是并发真正的来源
async def main():
    results = []
    wall_start = time.perf_counter()
    #列表推导生成10个worker, gather让他们同时飞
    #关键在await会“让出”： 一个请求等网络是，另一个协程立刻顶上，10个请求体同时在空中
    await asyncio.gather(*[worker(20, results) for _ in range(10)])
    wall = time.perf_counter() - wall_start

    #3.分位数--排序后取位置。p50就是中位数：一半请求比他快
    lats = sorted(x[0] for x in results)
    ok = sum(1 for x in results if x[1] == 200)
    n = len(lats)
    print(f"总请求: {n}, 成功率: {ok / n * 100:.1f}%")
    print(f"p50: {lats[n // 2]:.1f}ms  p95: {lats[int(n * 0.95)]:.1f}ms  max: {lats[-1]:.1f}ms")
    print(f"吞吐: {n / wall:.0f} req/s (墙钟 {wall:.2f}s)")

asyncio.run(main())
