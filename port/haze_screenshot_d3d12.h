/* Screenshot capture inside the renderer TU. A request copies the presented
 * backbuffer (window size, after aspect scaling, before the overlay and any
 * notice) into a readback buffer within the same frame's command list. The
 * next present signals a private fence behind that submission; once the fence
 * completes, the rows go to haze_screenshot_save's worker. The render thread
 * never waits for the GPU or the disk. */
#include "haze_screenshot.h"
static struct {
    ID3D12Resource* buffer;
    ID3D12Fence* fence;
    UINT64 capacity, value;
    int stage; /* 0 idle, 1 copy recorded, 2 fence signalled */
    u32 width, height, pitch;
} haze_shot;
static void haze_screenshot_destroy(void) {
    /* Process teardown: an unfinished capture is abandoned with its frame. */
    if (haze_shot.buffer) haze_shot.buffer->lpVtbl->Release(haze_shot.buffer);
    if (haze_shot.fence) haze_shot.fence->lpVtbl->Release(haze_shot.fence);
    memset(&haze_shot,0,sizeof haze_shot);
}
static void haze_screenshot_finish(void) {
    u8* mapped=NULL;
    const D3D12_RANGE read={0,(SIZE_T)haze_shot.pitch*haze_shot.height};
    u8* rgba=(u8*)malloc((size_t)haze_shot.width*haze_shot.height*4);
    if (rgba && SUCCEEDED(haze_shot.buffer->lpVtbl->Map(haze_shot.buffer,0,&read,(void**)&mapped))) {
        for (u32 y=0;y<haze_shot.height;++y)
            memcpy(rgba+(size_t)y*haze_shot.width*4,mapped+(size_t)y*haze_shot.pitch,(size_t)haze_shot.width*4);
        const D3D12_RANGE written={0,0};
        haze_shot.buffer->lpVtbl->Unmap(haze_shot.buffer,0,&written);
        haze_screenshot_save(rgba,haze_shot.width,haze_shot.height);
    } else {
        free(rgba);
        haze_overlay_notice("SCREENSHOT FAILED","CANNOT READ THE FRAME");
    }
}
static void haze_screenshot_capture(uint32_t backbuffer) {
    if (haze_shot.stage==1) {
        /* The previous frame's list, with the copy, has been submitted. */
        if (SUCCEEDED(g.queue->lpVtbl->Signal(g.queue,haze_shot.fence,++haze_shot.value))) haze_shot.stage=2;
        else { haze_shot.stage=0; haze_overlay_notice("SCREENSHOT FAILED","CANNOT READ THE FRAME"); }
    } else if (haze_shot.stage==2 && haze_shot.fence->lpVtbl->GetCompletedValue(haze_shot.fence)>=haze_shot.value) {
        haze_shot.stage=0;
        haze_screenshot_finish();
    }
    if (haze_shot.stage || !haze_screenshot_take_request()) return;
    const u32 width=g_ld_swap_w, height=g_ld_swap_h, pitch=(width*4+255)&~255u;
    const UINT64 size=(UINT64)pitch*height;
    HRESULT hr=S_OK;
    if (!haze_shot.fence)
        hr=g.dev->lpVtbl->CreateFence(g.dev,0,D3D12_FENCE_FLAG_NONE,&IID_ID3D12Fence,(void**)&haze_shot.fence);
    if (SUCCEEDED(hr) && haze_shot.capacity<size) {
        if (haze_shot.buffer) { haze_shot.buffer->lpVtbl->Release(haze_shot.buffer); haze_shot.buffer=NULL; }
        haze_shot.capacity=0;
        D3D12_HEAP_PROPERTIES heap={0}; heap.Type=D3D12_HEAP_TYPE_READBACK;
        D3D12_RESOURCE_DESC desc={0}; desc.Dimension=D3D12_RESOURCE_DIMENSION_BUFFER;
        desc.Width=size; desc.Height=1; desc.DepthOrArraySize=1; desc.MipLevels=1;
        desc.SampleDesc.Count=1; desc.Layout=D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
        hr=g.dev->lpVtbl->CreateCommittedResource(g.dev,&heap,D3D12_HEAP_FLAG_NONE,&desc,
            D3D12_RESOURCE_STATE_COPY_DEST,NULL,&IID_ID3D12Resource,(void**)&haze_shot.buffer);
        if (SUCCEEDED(hr)) haze_shot.capacity=size;
    }
    if (FAILED(hr) || !width || !height) {
        haze_overlay_notice("SCREENSHOT FAILED","NOT ENOUGH GRAPHICS MEMORY");
        return;
    }
    ID3D12Resource* bb=g.backbuf[backbuffer];
    D3D12_RESOURCE_BARRIER barrier={0};
    barrier.Type=D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
    barrier.Transition.pResource=bb;
    barrier.Transition.Subresource=D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES;
    barrier.Transition.StateBefore=D3D12_RESOURCE_STATE_PRESENT;
    barrier.Transition.StateAfter=D3D12_RESOURCE_STATE_COPY_SOURCE;
    g.list->lpVtbl->ResourceBarrier(g.list,1,&barrier);
    D3D12_TEXTURE_COPY_LOCATION to={0}, from={0};
    to.pResource=haze_shot.buffer; to.Type=D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
    to.PlacedFootprint.Footprint.Format=DXGI_FORMAT_R8G8B8A8_UNORM;
    to.PlacedFootprint.Footprint.Width=width; to.PlacedFootprint.Footprint.Height=height;
    to.PlacedFootprint.Footprint.Depth=1; to.PlacedFootprint.Footprint.RowPitch=pitch;
    from.pResource=bb; from.Type=D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
    g.list->lpVtbl->CopyTextureRegion(g.list,&to,0,0,0,&from,NULL);
    barrier.Transition.StateBefore=D3D12_RESOURCE_STATE_COPY_SOURCE;
    barrier.Transition.StateAfter=D3D12_RESOURCE_STATE_PRESENT;
    g.list->lpVtbl->ResourceBarrier(g.list,1,&barrier);
    haze_shot.width=width; haze_shot.height=height; haze_shot.pitch=pitch;
    haze_shot.stage=1;
}
