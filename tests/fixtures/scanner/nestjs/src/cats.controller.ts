import { Controller, Get, Post, Param } from "@nestjs/common";

@Controller("cats")
export class CatsController {
  @Get()
  findAll() {}

  @Get(":id")
  findOne(@Param("id") id: string) {}

  @Post()
  create() {}
}
