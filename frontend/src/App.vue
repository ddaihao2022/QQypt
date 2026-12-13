<template>
  <a-config-provider :locale="zhCN" :theme="brandTheme">
    <router-view />
  </a-config-provider>
</template>

<script setup>
import zhCN from 'ant-design-vue/es/locale/zh_CN'
import dayjs from 'dayjs'
import 'dayjs/locale/zh-cn'
import { brandTheme } from '@/styles/brand-theme'

dayjs.locale('zh-cn')
</script>
