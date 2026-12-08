# Helios Distributed Cache — Engineering Spec v2.4

## Architecture & Cross-AZ Durability

Helios is an in-memory, horizontally scalable key-value cache designed for latency-sensitive services that cannot tolerate a cold cache after an availability-zone failure. A Helios cluster is a set of storage nodes organised into three availability zones. Every key is owned by a primary node and replicated to additional nodes in different zones, so that the loss of an entire zone never removes the last copy of a value.

Durability is controlled by two parameters. The replication factor is RF = 3: each key is stored on three nodes, and the replication planner guarantees that no two replicas of the same key share an availability zone. Writes are acknowledged once a write quorum of W = 2 replicas has confirmed the write, while the third replica is updated asynchronously. Reads default to a read quorum of R = 1 for the lowest latency; clients that need read-your-writes semantics can request R = 2, which together with W = 2 satisfies R + W > RF.

Writes use a leaderless protocol with hybrid logical clocks. When two writes to the same key race, the write with the higher clock wins and the losing value is discarded during anti-entropy repair. Anti-entropy runs continuously in the background, comparing Merkle-tree digests between replicas and streaming only the differing key ranges, which keeps repair traffic below 3% of the cluster's network capacity under normal load.

Helios does not persist values to disk on the hot path. Optional snapshotting writes a point-in-time image to object storage every 15 minutes so a full-cluster restart can be warmed from the most recent snapshot instead of from a cold start. Snapshots are a recovery aid, not a durability guarantee; the durability contract is the replication factor and write quorum described above.

## Performance Benchmarks

### Tier Specifications

Helios offers two node tiers. Tier-1 nodes keep the full dataset in DRAM and are intended for the hottest keys; Tier-2 nodes trade latency for capacity by keeping cold values in a compressed in-memory format. Figures below were measured on a three-zone cluster at a sustained 10k operations per second per node with 256-byte values.

| Tier | Memory per node | p99 Read | p99 Write | Eviction Policy | Trigger |
| --- | --- | --- | --- | --- | --- |
| Tier-1 | 64 GB DRAM | 0.9 ms | 1.8 ms | LRU-K (K=2) | Memory above 85% utilization |
| Tier-2 | 256 GB compressed | 2.6 ms | 4.7 ms | LFU-TinyLFU | Memory above 92% utilization |

## Consistent Hashing

Keys are placed on a hash ring so that adding or removing a node moves only a small fraction of the keyspace. Each physical server owns many virtual nodes to even out load. The reference implementation below shows how the ring is built and how a rebalance computes the key range that must move when membership changes.

```typescript
import { fnv1a } from "./hash";

const VIRTUAL_NODES_PER_SERVER = 150;
const HASH_FUNCTION = "FNV-1a";

export class ConsistentHashRing {
  private ring: { token: number; server: string }[] = [];

  addServer(server: string): void {
    for (let i = 0; i < VIRTUAL_NODES_PER_SERVER; i++) {
      this.ring.push({ token: fnv1a(`${server}#${i}`), server });
    }
    this.ring.sort((a, b) => a.token - b.token);
  }

  removeServer(server: string): void {
    this.ring = this.ring.filter((v) => v.server !== server);
  }

  /** Returns the first `count` distinct servers clockwise from the key's token. */
  lookup(key: string, count = 3): string[] {
    const token = fnv1a(key);
    const start = this.ring.findIndex((v) => v.token >= token);
    const owners = new Set<string>();
    for (let i = 0; owners.size < count && i < this.ring.length; i++) {
      owners.add(this.ring[(Math.max(start, 0) + i) % this.ring.length].server);
    }
    return [...owners];
  }

  /** Token range that must stream to a newly added server. */
  rebalanceRange(server: string): [number, number][] {
    return this.ring
      .map((v, i) => ({ v, prev: this.ring[(i - 1 + this.ring.length) % this.ring.length] }))
      .filter(({ v }) => v.server === server)
      .map(({ v, prev }) => [prev.token, v.token] as [number, number]);
  }
}
```

## Health Checks & Failure Detection

Every node sends a heartbeat to its peers every 500 ms. A peer that misses 6 consecutive heartbeats is marked suspect, and a peer that remains silent for 5 seconds is declared failed by a majority vote of at least two zones. The detector uses a phi-accrual model, so the suspicion threshold adapts to observed network jitter instead of relying on a fixed timeout alone.

When a node is declared failed, the ring is updated and the surviving replicas begin to re-replicate the affected key ranges. The coordinator calls rebalanceRange for the lost server to determine which token ranges lost a replica, then streams those ranges to the next servers clockwise on the ring. Rebalancing is rate-limited to 20% of node bandwidth so recovery traffic does not starve foreground requests; during an outage, reads for affected keys are served from the remaining replicas, and writes continue as long as the write quorum of 2 is still reachable.

```mermaid
sequenceDiagram
    participant N as Node
    participant P as Peers
    participant C as Coordinator
    N->>P: heartbeat every 500 ms
    P-->>P: missed 6 heartbeats, mark suspect
    P->>C: majority vote, node failed
    C->>C: rebalanceRange(failed server)
    C->>P: stream affected ranges
```
