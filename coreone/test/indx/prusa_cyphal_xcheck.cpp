// Cross-check of klippy/extras/cyphal_can.py against the Cyphal code of
// Prusa's firmware: its copy of libcanard (frames, transfers) and the
// serialization code that nunavut generates from its DSDL definitions.
// See prusa_cyphal_xcheck.py, which builds and drives this.
//
// This file may be distributed under the terms of the GNU GPLv3 license.

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "canard.h"
#include "prusa3d/tool_offset_sensor/Config_1_0.h"
#include "prusa3d/tool_offset_sensor/Data_1_0.h"
#include "prusa3d/tool_offset_sensor/Status_1_0.h"
#include "uavcan/node/ExecuteCommand_1_3.h"
#include "uavcan/node/GetInfo_1_0.h"
#include "uavcan/node/Heartbeat_1_0.h"
#include "uavcan/pnp/NodeIDAllocationData_2_0.h"

#define BUF_SIZE 1024

static void *mem_alloc(CanardInstance *ins, size_t amount)
{
    (void)ins;
    return malloc(amount);
}

static void mem_free(CanardInstance *ins, void *pointer)
{
    (void)ins;
    free(pointer);
}

// Parse a string of hex digits ("-" stands for nothing)
static size_t parse_hex(const char *s, uint8_t *out)
{
    size_t n = 0;
    if (!strcmp(s, "-"))
        return 0;
    for (; s[0] && s[1] && n < BUF_SIZE; s += 2, n++) {
        unsigned v;
        sscanf(s, "%2x", &v);
        out[n] = (uint8_t)v;
    }
    return n;
}

static void print_hex(const uint8_t *data, size_t n)
{
    if (!n)
        printf("-");
    for (size_t i = 0; i < n; i++)
        printf("%02x", data[i]);
}

static void fail(const char *what)
{
    printf("error %s\n", what);
}

#define SERIALIZE(type, obj) do { \
        uint8_t buf_[BUF_SIZE]; size_t size_ = sizeof(buf_); \
        if (type ## _serialize_(&(obj), buf_, &size_) < 0) { \
            fail("serialize"); \
        } else { \
            print_hex(buf_, size_); printf("\n"); \
        } \
    } while (0)

#define DESERIALIZE(type, obj, hex) \
    (size = parse_hex(hex, buf), \
     type ## _deserialize_(&(obj), buf, &size) >= 0)

static void do_ser(char **w, int n)
{
    const char *type = w[1];
    if (!strcmp(type, "heartbeat") && n == 6) {
        uavcan_node_Heartbeat_1_0 o = { 0 };
        o.uptime = strtoul(w[2], NULL, 0);
        o.health.value = atoi(w[3]);
        o.mode.value = atoi(w[4]);
        o.vendor_specific_status_code = atoi(w[5]);
        SERIALIZE(uavcan_node_Heartbeat_1_0, o);
    } else if (!strcmp(type, "alloc") && n == 4) {
        uavcan_pnp_NodeIDAllocationData_2_0 o = { 0 };
        uint8_t uid[BUF_SIZE];
        o.node_id.value = atoi(w[2]);
        parse_hex(w[3], uid);
        memcpy(o.unique_id, uid, sizeof(o.unique_id));
        SERIALIZE(uavcan_pnp_NodeIDAllocationData_2_0, o);
    } else if (!strcmp(type, "exec_req") && n == 4) {
        uavcan_node_ExecuteCommand_Request_1_3 o = { 0 };
        uint8_t p[BUF_SIZE];
        o.command = atoi(w[2]);
        o.parameter.count = parse_hex(w[3], p);
        memcpy(o.parameter.elements, p, o.parameter.count);
        SERIALIZE(uavcan_node_ExecuteCommand_Request_1_3, o);
    } else if (!strcmp(type, "exec_resp") && n == 4) {
        uavcan_node_ExecuteCommand_Response_1_3 o = { 0 };
        uint8_t p[BUF_SIZE];
        o.status = atoi(w[2]);
        o.output.count = parse_hex(w[3], p);
        memcpy(o.output.elements, p, o.output.count);
        SERIALIZE(uavcan_node_ExecuteCommand_Response_1_3, o);
    } else if (!strcmp(type, "getinfo") && n == 8) {
        uavcan_node_GetInfo_Response_1_0 o = { 0 };
        uint8_t p[BUF_SIZE];
        o.protocol_version.major = 1;
        o.name.count = parse_hex(w[2], p);
        memcpy(o.name.elements, p, o.name.count);
        parse_hex(w[3], p);
        memcpy(o.unique_id, p, sizeof(o.unique_id));
        o.hardware_version.major = atoi(w[4]);
        o.hardware_version.minor = atoi(w[5]);
        o.software_version.major = atoi(w[6]);
        o.software_version.minor = atoi(w[7]);
        SERIALIZE(uavcan_node_GetInfo_Response_1_0, o);
    } else if (!strcmp(type, "config") && n == 4) {
        prusa3d_tool_offset_sensor_Config_Request_1_0 o = { 0 };
        o.ch0_enabled = atoi(w[2]);
        o.ch1_enabled = atoi(w[3]);
        SERIALIZE(prusa3d_tool_offset_sensor_Config_Request_1_0, o);
    } else if (!strcmp(type, "status") && n == 8) {
        prusa3d_tool_offset_sensor_Status_1_0 o = { 0 };
        o.faults.bitmask = strtoul(w[2], NULL, 0);
        o.time_sync_precise = atoi(w[3]);
        o.ch0_active = atoi(w[4]);
        o.ch1_active = atoi(w[5]);
        o.sensor_fault = atoi(w[6]);
        o.sensor_errors = atoi(w[7]);
        SERIALIZE(prusa3d_tool_offset_sensor_Status_1_0, o);
    } else if (!strcmp(type, "data") && n >= 5) {
        // sequence, period, then the samples
        prusa3d_tool_offset_sensor_Data_1_0 o = { 0 };
        o.sequence = atoi(w[2]);
        o.period_microsecond = strtoul(w[3], NULL, 0);
        o.sample = strtol(w[4], NULL, 0);
        long prev = o.sample;
        for (int i = 5; i < n; i++) {
            long v = strtol(w[i], NULL, 0);
            o.deltas.elements[o.deltas.count++] = (int16_t)(v - prev);
            prev = v;
        }
        SERIALIZE(prusa3d_tool_offset_sensor_Data_1_0, o);
    } else {
        fail("ser arguments");
    }
}

static void do_des(char **w, int n)
{
    static uint8_t buf[BUF_SIZE];
    size_t size;
    const char *type = w[1];
    if (n != 3) {
        fail("des arguments");
    } else if (!strcmp(type, "heartbeat")) {
        uavcan_node_Heartbeat_1_0 o;
        if (!DESERIALIZE(uavcan_node_Heartbeat_1_0, o, w[2]))
            return fail("deserialize");
        printf("%lu %d %d %d\n", (unsigned long)o.uptime, o.health.value,
               o.mode.value, o.vendor_specific_status_code);
    } else if (!strcmp(type, "alloc")) {
        uavcan_pnp_NodeIDAllocationData_2_0 o;
        if (!DESERIALIZE(uavcan_pnp_NodeIDAllocationData_2_0, o, w[2]))
            return fail("deserialize");
        printf("%d ", o.node_id.value);
        print_hex(o.unique_id, sizeof(o.unique_id));
        printf("\n");
    } else if (!strcmp(type, "exec_req")) {
        uavcan_node_ExecuteCommand_Request_1_3 o;
        if (!DESERIALIZE(uavcan_node_ExecuteCommand_Request_1_3, o, w[2]))
            return fail("deserialize");
        printf("%d ", o.command);
        print_hex(o.parameter.elements, o.parameter.count);
        printf("\n");
    } else if (!strcmp(type, "exec_resp")) {
        uavcan_node_ExecuteCommand_Response_1_3 o;
        if (!DESERIALIZE(uavcan_node_ExecuteCommand_Response_1_3, o, w[2]))
            return fail("deserialize");
        printf("%d ", o.status);
        print_hex(o.output.elements, o.output.count);
        printf("\n");
    } else if (!strcmp(type, "getinfo")) {
        uavcan_node_GetInfo_Response_1_0 o;
        if (!DESERIALIZE(uavcan_node_GetInfo_Response_1_0, o, w[2]))
            return fail("deserialize");
        print_hex(o.name.elements, o.name.count);
        printf(" ");
        print_hex(o.unique_id, sizeof(o.unique_id));
        printf(" %d %d %d %d\n", o.hardware_version.major,
               o.hardware_version.minor, o.software_version.major,
               o.software_version.minor);
    } else if (!strcmp(type, "config")) {
        prusa3d_tool_offset_sensor_Config_Request_1_0 o;
        if (!DESERIALIZE(prusa3d_tool_offset_sensor_Config_Request_1_0, o
                         , w[2]))
            return fail("deserialize");
        printf("%d %d\n", o.ch0_enabled, o.ch1_enabled);
    } else if (!strcmp(type, "status")) {
        prusa3d_tool_offset_sensor_Status_1_0 o;
        if (!DESERIALIZE(prusa3d_tool_offset_sensor_Status_1_0, o, w[2]))
            return fail("deserialize");
        printf("%lu %d %d %d %d %d\n", (unsigned long)o.faults.bitmask,
               o.time_sync_precise, o.ch0_active, o.ch1_active,
               o.sensor_fault, o.sensor_errors);
    } else if (!strcmp(type, "data")) {
        prusa3d_tool_offset_sensor_Data_1_0 o;
        if (!DESERIALIZE(prusa3d_tool_offset_sensor_Data_1_0, o, w[2]))
            return fail("deserialize");
        long v = o.sample;
        printf("%d %lu %ld", o.sequence, (unsigned long)o.period_microsecond
               , v);
        for (size_t i = 0; i < o.deltas.count; i++) {
            v += o.deltas.elements[i];
            printf(" %ld", v);
        }
        printf("\n");
    } else {
        fail("des type");
    }
}

// tx <kind> <port> <priority> <source> <destination> <transfer id> <hex>
static void do_tx(char **w, int n)
{
    static uint8_t payload[BUF_SIZE];
    if (n != 8)
        return fail("tx arguments");
    CanardInstance ins = canardInit(mem_alloc, mem_free);
    ins.node_id = atoi(w[4]);
    CanardTxQueue que = canardTxInit(100, CANARD_MTU_CAN_FD);
    CanardTransferMetadata meta;
    meta.priority = (CanardPriority)atoi(w[3]);
    meta.transfer_kind = (CanardTransferKind)atoi(w[1]);
    meta.port_id = (CanardPortID)atoi(w[2]);
    // (a message goes to everyone)
    meta.remote_node_id = (meta.transfer_kind == CanardTransferKindMessage
                           ? CANARD_NODE_ID_UNSET : (CanardNodeID)atoi(w[5]));
    meta.transfer_id = (CanardTransferID)atoi(w[6]);
    size_t size = parse_hex(w[7], payload);
    int32_t ret = canardTxPush(&que, &ins, 0, &meta, size, payload);
    if (ret < 0) {
        printf("frames 0\n");
        return;
    }
    printf("frames %d\n", (int)ret);
    const CanardTxQueueItem *item;
    while ((item = canardTxPeek(&que))) {
        printf("%08lx ", (unsigned long)item->frame.extended_can_id);
        print_hex((const uint8_t *)item->frame.payload,
                  item->frame.payload_size);
        printf("\n");
        free(canardTxPop(&que, item));
    }
}

// rx <kind> <port> <own node id> <count>, then that many frames (an
// identifier and the data, both in hex)
static void do_rx(char **w, int n)
{
    static uint8_t data[BUF_SIZE];
    static char line[4 * BUF_SIZE], hex[4 * BUF_SIZE];
    if (n != 5)
        return fail("rx arguments");
    CanardInstance ins = canardInit(mem_alloc, mem_free);
    ins.node_id = atoi(w[3]);
    CanardRxSubscription sub;
    canardRxSubscribe(&ins, (CanardTransferKind)atoi(w[1]),
                      (CanardPortID)atoi(w[2]), BUF_SIZE, 2000000, &sub);
    int count = atoi(w[4]);
    for (int i = 0; i < count; i++) {
        unsigned long id;
        if (!fgets(line, sizeof(line), stdin)
            || sscanf(line, "%lx %s", &id, hex) != 2)
            return fail("rx frame");
        CanardFrame frame;
        frame.extended_can_id = (uint32_t)id;
        frame.payload_size = parse_hex(hex, data);
        frame.payload = data;
        CanardRxTransfer transfer;
        int8_t ret = canardRxAccept(&ins, 1000 * (i + 1), &frame, 0
                                    , &transfer, NULL);
        if (ret != 1)
            continue;
        printf("transfer %d %d %d ", transfer.metadata.priority,
               transfer.metadata.remote_node_id,
               transfer.metadata.transfer_id);
        print_hex((const uint8_t *)transfer.payload, transfer.payload_size);
        printf("\n");
        free(transfer.payload);
    }
    printf("end\n");
}

int main(void)
{
    static char line[16 * BUF_SIZE];
    while (fgets(line, sizeof(line), stdin)) {
        char *w[64];
        int n = 0;
        for (char *p = strtok(line, " \r\n"); p && n < 64
             ; p = strtok(NULL, " \r\n"))
            w[n++] = p;
        if (!n)
            continue;
        if (!strcmp(w[0], "ser") && n >= 2)
            do_ser(w, n);
        else if (!strcmp(w[0], "des") && n >= 2)
            do_des(w, n);
        else if (!strcmp(w[0], "tx"))
            do_tx(w, n);
        else if (!strcmp(w[0], "rx"))
            do_rx(w, n);
        else if (!strcmp(w[0], "constants"))
            printf("%d %d %d %d\n", CANARD_NODE_ID_MAX, CANARD_MTU_CAN_FD,
                   prusa3d_tool_offset_sensor_Data_1_0_deltas_ARRAY_CAPACITY_,
                   uavcan_pnp_NodeIDAllocationData_2_0_FIXED_PORT_ID_);
        else
            fail("command");
        fflush(stdout);
    }
    return 0;
}
