import os, sys, time, asyncio
sys.path.insert(0, os.getcwd())
from app.shopify.client_factory import get_shopify_client_for_store

async def main():
    app_id = 'app_fe133542b00d41e29b5eec11f64e75db'
    shop = 'greenroot-vaezy4pd.myshopify.com'
    
    t0 = time.perf_counter()
    print("Getting client...")
    client = get_shopify_client_for_store(app_id, shop, use_cache=False)
    t1 = time.perf_counter()
    print(f"Got client in {(t1-t0)*1000:.2f} ms")
    
    print("Testing connection...")
    t2 = time.perf_counter()
    res = await client.test_connection()
    t3 = time.perf_counter()
    print(f"test_connection took {(t3-t2)*1000:.2f} ms: {res}")

asyncio.run(main())
