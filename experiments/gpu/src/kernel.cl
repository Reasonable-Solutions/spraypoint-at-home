// Integer-only reference interpreter. One work item owns an entire realization:
// no floating point, shared writes, atomics, or nondeterministic reductions.
ulong mix64(ulong x) {
    x += 0x9e3779b97f4a7c15UL;
    x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9UL;
    x = (x ^ (x >> 27)) * 0x94d049bb133111ebUL;
    return x ^ (x >> 31);
}
uint rotr(uint x, uint n) { return (x >> n) | (x << (32-n)); }
void g(uint *v, uint a, uint b, uint c, uint d, uint x, uint y) {
    v[a] += v[b] + x; v[d] = rotr(v[d] ^ v[a], 16);
    v[c] += v[d]; v[b] = rotr(v[b] ^ v[c], 12);
    v[a] += v[b] + y; v[d] = rotr(v[d] ^ v[a], 8);
    v[c] += v[d]; v[b] = rotr(v[b] ^ v[c], 7);
}
__constant uint iv[8] = {0x6A09E667,0xBB67AE85,0x3C6EF372,0xA54FF53A,0x510E527F,0x9B05688C,0x1F83D9AB,0x5BE0CD19};
__constant uint perm[16] = {2,6,3,10,7,0,4,13,1,11,12,5,9,14,15,8};
void compress(uint *cv, uint *m, uint len, uint flags) {
    uint v[16];
    for (uint i=0;i<8;i++) v[i]=cv[i];
    for (uint i=0;i<4;i++) v[i+8]=iv[i];
    v[12]=0; v[13]=0; v[14]=len; v[15]=flags;
    for (uint r=0;r<7;r++) {
        g(v,0,4,8,12,m[0],m[1]); g(v,1,5,9,13,m[2],m[3]);
        g(v,2,6,10,14,m[4],m[5]); g(v,3,7,11,15,m[6],m[7]);
        g(v,0,5,10,15,m[8],m[9]); g(v,1,6,11,12,m[10],m[11]);
        g(v,2,7,8,13,m[12],m[13]); g(v,3,4,9,14,m[14],m[15]);
        uint next[16]; for (uint i=0;i<16;i++) next[i]=m[perm[i]];
        for (uint i=0;i<16;i++) m[i]=next[i];
    }
    for (uint i=0;i<8;i++) cv[i]=v[i]^v[i+8];
}
// Specialized single-chunk BLAKE3 of the existing 97-byte domain/field message.
// See BLAKE3 specification; cross-tested against the repository's blake3 crate.
__constant uchar domain[] = "spraypoint-independent-choice-v1";
ulong independent_word(ulong master, ulong seed, ulong src, ulong dst, ulong flow, ulong router, ulong context, ulong counter) {
    uchar bytes[128]; for (uint i=0;i<128;i++) bytes[i]=0;
    for (uint i=0;i<sizeof(domain);i++) bytes[i]=domain[i];
    ulong fields[8]={master,seed,src,dst,flow,router,context,counter};
    for (uint i=0;i<8;i++) for (uint j=0;j<8;j++) bytes[sizeof(domain)+8*i+j]=(uchar)(fields[i]>>(8*j));
    uint cv[8]; for (uint i=0;i<8;i++) cv[i]=iv[i];
    for (uint block=0;block<2;block++) {
        uint m[16];
        for (uint i=0;i<16;i++) {
            m[i]=0; for (uint j=0;j<4;j++) m[i]|=((uint)bytes[64*block+4*i+j])<<(8*j);
        }
        compress(cv,m,block==0 ? 64 : sizeof(domain),block==0 ? 1 : 10);
    }
    return ((ulong)cv[1]<<32)|cv[0];
}
ulong ticket(ulong mode, ulong master, ulong seed, ulong src, ulong dst, ulong flow, ulong router, ulong context, ulong total) {
    if (mode==0) {
        ulong fields[6]={0x464c4f57UL,src,dst,flow,router,context};
        for (uint i=0;i<6;i++) seed=mix64(seed^(fields[i]+1));
        return seed%total;
    }
    if (total==1) return 0;
    ulong threshold=(-total)%total;
    for (ulong counter=0;;counter++) {
        ulong word=independent_word(master,seed,src,dst,flow,router,context,counter);
        if (word>=threshold) return word%total;
    }
}
__kernel void tickets(__global const ulong *input, __global ulong *output) {
    size_t i=get_global_id(0); __global const ulong *a=input+10*i;
    output[i]=ticket(a[0],a[1],a[2],a[3],a[4],a[5],a[6],a[7],a[8]);
    output[get_global_size(0)+i]=independent_word(a[1],a[2],a[3],a[4],a[5],a[6],a[7],a[9]);
}
// Little-endian pair of limbs; exact checked u128 addition of one u64 demand.
uint add128(__global ulong *a, ulong x) {
    ulong before=a[0]; a[0]+=x;
    if (a[0]<before) { a[1]++; if (a[1]==0) return 1; }
    return 0;
}
__kernel void carry_test(__global const ulong *input, __global ulong *output) {
    size_t i=get_global_id(0);
    output[3*i]=input[3*i]; output[3*i+1]=input[3*i+1];
    output[3*i+2]=add128(output+3*i,input[3*i+2]);
}
__kernel void realize(__global const ulong *meta, __global const ulong *routers,
    __global const ulong *entries, __global const ulong *hops,
    __global const ulong *flows, __global const ulong *draws, __global ulong *output) {
    size_t sample=get_global_id(0);
    ulong n=meta[0], edges=meta[1], flow_count=meta[2];
    ulong stride=2*edges+5;
    __global ulong *out=output+sample*stride;
    for (ulong i=0;i<stride;i++) out[i]=0;
    __global const ulong *draw=draws+3*sample;
    for (ulong fi=0;fi<flow_count;fi++) {
        // src ID, dst ID, flow ID, demand, src router slot, ingress context, dst slot
        __global const ulong *f=flows+7*fi;
        ulong router=f[4], context=f[5]; uint delivered=0;
        // More than 2*n visits implies a repeated (router,context), i.e. a loop.
        for (ulong step=0;step<2*n;step++) {
            __global const ulong *e=entries+4*((f[6]*n+router)*2+context);
            if (e[2]==1) { if(add128(out+2*edges,f[3])) { out[stride-1]=3; return; } delivered=1; break; }
            if (e[2]!=2) { out[stride-1]=1; return; }
            ulong pick=ticket(draw[0],draw[1],draw[2],f[0],f[1],f[2],routers[router],context,e[3]);
            uint selected=0;
            for (ulong hi=0;hi<e[1];hi++) {
                __global const ulong *h=hops+4*(e[0]+hi);
                if (pick<h[2]) {
                    if(add128(out+2*h[1],f[3]) || add128(out+2*edges+2,f[3])) { out[stride-1]=3; return; }
                    router=h[0]; context=h[3]; selected=1; break;
                }
                pick-=h[2];
            }
            if (!selected) { out[stride-1]=4; return; }
        }
        if (!delivered) { out[stride-1]=2; return; }
    }
}

// Revised layout: one lane per (realization, flow). Coalesced step-major paths,
// with exact, checked load reduction on the host. All output words initialized.
__kernel void trace_flows(__global const ulong *meta, __global const ulong *routers,
    __global const ulong *entries, __global const ulong *hops,
    __global const ulong *flows, __global const ulong *draws, __global ulong *output) {
    size_t item=get_global_id(0), count=meta[4];
    ulong n=meta[0], flow_count=meta[2], bound=meta[3];
    for (ulong i=0;i<bound+2;i++) output[i*count+item]=0;
    __global const ulong *f=flows+7*(item%flow_count);
    __global const ulong *draw=draws+3*(item/flow_count);
    ulong router=f[4], context=f[5], length=0;
    for (ulong step=0;step<=bound;step++) {
        __global const ulong *e=entries+4*((f[6]*n+router)*2+context);
        if (e[2]==1) {output[count+item]=length; return;}
        if (e[2]!=2) {output[item]=1; return;}
        if (length==bound) {output[item]=2; return;}
        ulong pick=ticket(draw[0],draw[1],draw[2],f[0],f[1],f[2],routers[router],context,e[3]);
        uint selected=0;
        for (ulong hi=0;hi<e[1];hi++) {
            __global const ulong *h=hops+4*(e[0]+hi);
            if(pick<h[2]) {
                output[(2+length)*count+item]=h[1]; length++;
                router=h[0]; context=h[3]; selected=1; break;
            }
            pick-=h[2];
        }
        if(!selected) {output[item]=4; return;}
    }
    output[item]=2;
}
