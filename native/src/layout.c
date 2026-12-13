#include <stdio.h>
#include <stddef.h>
#include "lstate.h"
#include "lobject.h"

int main(void) {
  printf("sizeof_lua_State %zu\n", sizeof(lua_State));
  printf("next %zu\n", offsetof(lua_State, next));
  printf("tt %zu\n", offsetof(lua_State, tt));
  printf("marked %zu\n", offsetof(lua_State, marked));
  printf("status %zu\n", offsetof(lua_State, status));
  printf("allowhook %zu\n", offsetof(lua_State, allowhook));
  printf("nci %zu\n", offsetof(lua_State, nci));
  printf("top %zu\n", offsetof(lua_State, top));
  printf("l_G %zu\n", offsetof(lua_State, l_G));
  printf("ci %zu\n", offsetof(lua_State, ci));
  printf("stack_last %zu\n", offsetof(lua_State, stack_last));
  printf("stack %zu\n", offsetof(lua_State, stack));
  printf("base_ci %zu\n", offsetof(lua_State, base_ci));
  printf("sizeof_global_State %zu\n", sizeof(global_State));
  printf("g_frealloc %zu\n", offsetof(global_State, frealloc));
  printf("g_mainthread %zu\n", offsetof(global_State, mainthread));
  printf("g_registry %zu\n", offsetof(global_State, l_registry));
  printf("sizeof_TValue %zu\n", sizeof(TValue));
  printf("sizeof_CallInfo %zu\n", sizeof(CallInfo));
  printf("ci_func %zu\n", offsetof(CallInfo, func));
  printf("sizeof_TString %zu\n", sizeof(TString));
  printf("ts_shrlen %zu\n", offsetof(TString, shrlen));
  printf("sizeof_Table %zu\n", sizeof(Table));
  printf("t_node %zu\n", offsetof(Table, node));
  printf("t_array %zu\n", offsetof(Table, array));
  printf("t_alimit %zu\n", offsetof(Table, alimit));
  printf("sizeof_Node %zu\n", sizeof(Node));
  printf("sizeof_TValue_raw %zu\n", sizeof(TValue));
  return 0;
}