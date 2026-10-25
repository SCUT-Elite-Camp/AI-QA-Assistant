import { customType } from 'drizzle-orm/pg-core'

// The public repositories and Python permission/expiry contract store epoch
// seconds. Preserve that representation while keeping Date objects in Web.
export const epochTimestamp=customType<{data:Date,driverData:number|string}>({
  dataType:()=> 'bigint',
  toDriver:value=>Math.floor(value.getTime()/1000),
  fromDriver:value=>new Date(Number(value)*1000),
})
